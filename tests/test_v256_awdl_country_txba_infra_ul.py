"""v2.5.6 regressions:
1. FIX-256-AWDL-CC: Eliminate IO80211AWDLPeerManager country:00 (6/44/44) desync
   across boot, MAC-reconfig, Wi-Fi toggle, and sleep/wake:
   - handleWCLAvailability(true) (both DriverAvailable and consumeMacReconfiguration
     early-return paths) re-schedules country sync after driver readiness when a
     confirmed non-world country was pending or interrupted by DRIVER_RESET_BEGIN/STOPPED.
   - deferWCLCountryUpdate(false) latches wclCountryReloadPending synchronously under
     the gate so an intervening IOC 449 (getWCL_CHANNELS_INFO) still schedules AWDL
     completion.
   - AWDLCountrySyncTracker + AirportItlwmAWDLInterface::maybeResyncAWDLCountry only
     latch notification when AWDL is actually enabled/running, resync once on OFF->ON
     enable or 44-only world-fallback schedule when Ch 149 is allowed, skip redundant
     resync on healthy Ch 149 wakes, and remain strictly loop-free per (country, epoch).
2. FIX-256-TXBA-PAUSED-STALL: Bounded paused-queue TXBA stall retirement
   (4.0 s when peer observed, 2.0 s when peer gone) + cross-domain Ch 6 non-parking
   when local and peer do not share a 5 GHz channel.
3. FIX-256-INFRA-UL: Real 802.11e QoS TID mapping in ieee80211_classify()
   (BE->0, BK->1, VI->4, VO->6), 8-TID ADDBA trigger bounds, CCMP+FCS byte_cnt
   overhead, BA-bounded ring marks, and 1.5 s Station 0 TX BA stall watchdog
   fallback to singleton TVQM.
4. Freestanding -mkernel -fapple-kext ABI verification (0 __cxa_guard_* symbols).
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

import test_regressions as support
from iwx_firmware import declarations as firmware_declarations
from test_offline import definition

ROOT = Path(__file__).resolve().parent.parent


class V256AwdlCountryTxbaInfraUlTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v256_fix_awdl_cc_reset_race_and_sync_reload_latch(self):
        wcl_defs = "\n\n".join(
            definition("AirportItlwm/WCL/WCL.cpp", name)
            for name in (
                "AirportItlwmSkywalkInterface::requestAWDLCountryResync",
                "AirportItlwmSkywalkInterface::deferWCLCountryUpdate",
                "AirportItlwmSkywalkInterface::wclCountryUpdateGated",
                "AirportItlwmSkywalkInterface::getWCL_CHANNELS_INFO",
                "AirportItlwmSkywalkInterface::handleWCLAvailability",
                "AirportItlwmSkywalkInterface::handleWCLEvent",
            )
        )
        src = (
            r"""
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <vector>

#define AIRPORT_WCL 1
#define __MAC_15_2 150200
#define __IO80211_TARGET __MAC_15_2
#include "AirportItlwm/WCL/WCL.hpp"

using IOReturn = int;
using UInt32 = uint32_t;
using thread_call_t = void *;

enum {
    kIOReturnSuccess = 0,
    kIOReturnBadArgument = 1,
    kIOReturnNotReady = 2,
    kIOReturnNotPermitted = 3,
    kIOReturnOffline = 4,
    kIOReturnError = 5
};
enum {
    APPLE80211_M_COUNTRY_CODE_CHANGED = 11,
    IEEE80211_CHAN_MAX = 255,
    IEEE80211_CHAN_DFS = 1,
    IEEE80211_CHAN_PASSIVE = 2,
    IEEE80211_FC0_SUBTYPE_BEACON = 0x80,
    IEEE80211_S_INIT = 0,
    IEEE80211_S_SCAN = 1
};
enum {
    IEEE80211_EVT_COUNTRY_CODE_UPDATE = 1,
    IEEE80211_EVT_DRIVER_RESET_BEGIN = 2,
    IEEE80211_EVT_DRIVER_READY = 3,
    IEEE80211_EVT_DRIVER_STOPPED = 4,
    IEEE80211_EVT_BEACON = 5,
    IEEE80211_EVT_STA_ASSOC_DONE = 6,
    IEEE80211_EVT_STA_DEAUTH = 7,
    IEEE80211_EVT_SCAN_DONE = 8
};

struct OSObject {};
struct apple80211ChannelInfo {};
struct apple80211_country_code_data { uint32_t version; char cc[3]; };
struct apple80211_rssi_data { int aggregate_rssi; };
struct ieee80211_channel { unsigned ic_flags = 0; bool five = false; };
struct ieee80211_node { uint8_t ni_bssid[6] = {}; uint64_t ni_txrate_kbps = 0; };
struct ieee80211_beacon_event {
    ieee80211_node *node = nullptr;
    const uint8_t *frame = nullptr;
    size_t frame_length = 0;
    const uint8_t *ies = nullptr;
    size_t length = 0;
    int isprobe = 0;
};
struct ieee80211com {
    int ic_state = IEEE80211_S_INIT;
    bool ic_chan_active[256] = {};
    ieee80211_channel ic_channels[256] = {};
    bool ic_wcl_mac_reconfig = false;
    bool ic_wcl_join_requested = false;
    unsigned ic_wcl_join_channel = 0;
    bool ic_wcl_enterprise = false;
    uint8_t ic_psk[32] = {};
    int ic_assoc_status = 0;
    int ic_deauth_reason = 0;
    ieee80211_node *ic_bss = nullptr;
};

static bool isset(const bool *p, unsigned i) { return p[i]; }
static bool IEEE80211_IS_CHAN_5GHZ(const ieee80211_channel *c) { return c->five; }
static bool IEEE80211_ADDR_EQ(const uint8_t *a, const uint8_t *b) { return memcmp(a, b, 6) == 0; }
static void explicit_bzero(void *p, size_t n) { memset(p, 0, n); }
static void *IOMalloc(size_t n) { return malloc(n); }
static void IOFree(void *p, size_t) { free(p); }

struct PendingCall {
    void (*fn)(void *, void *);
    void *arg;
};
static std::vector<PendingCall> gCalls;

static thread_call_t thread_call_allocate(void (*fn)(void *, void *), void *arg) {
    auto *p = new PendingCall{fn, arg};
    return p;
}
static void thread_call_enter(thread_call_t call) {
    auto *p = static_cast<PendingCall *>(call);
    gCalls.push_back(*p);
    delete p;
}

struct IOCommandGate {
    unsigned refs = 1;
    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    IOReturn runAction(IOReturn (*fn)(OSObject *, void *, void *, void *, void *),
                       void *a0 = nullptr, void *a1 = nullptr, void *a2 = nullptr, void *a3 = nullptr) {
        return fn(nullptr, a0, a1, a2, a3);
    }
};
static IOCommandGate gGate;
static IOCommandGate *_fCommandGate = &gGate;

struct IO80211WorkQueue {
    unsigned refs = 1;
    bool gated = true;
    bool on = false;
    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    bool inGate() const { return gated; }
    bool onThread() const { return on; }
};

struct DriverInfo {
    char fwCC[3] = {'0', '0', '\0'};
    const char *getFirmwareCountryCode() const { return fwCC; }
};

struct HalService {
    ieee80211com ic;
    DriverInfo info;
    ieee80211com *get80211Controller() { return &ic; }
    DriverInfo *getDriverInfo() { return &info; }
};

struct AWDLStub {
    unsigned refs = 1;
    bool ready = false;
    AirportWCL::AWDLCountrySyncTracker tracker = {};
    std::vector<unsigned> events;
    unsigned resetCount = 0;

    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    void postMessage(unsigned code, void *data, size_t size, bool sendToWcl) {
        assert(!data && !size && !sendToWcl);
        events.push_back(code);
    }
    void noteAWDLCountryNotified(const char *cc) {
        tracker.noteNotified(cc, ready);
    }
    void noteAWDLDriverReset() {
        ++resetCount;
        tracker.noteDriverReset();
    }
};

struct AirportItlwm {
    unsigned refs = 1;
    IO80211WorkQueue wq;
    AWDLStub awdlObj;
    AWDLStub *awdlInterface = &awdlObj;
    char effectiveCC[3] = {'0', '0', '\0'};
    std::vector<uint32_t> ctrlMessages;

    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    IO80211WorkQueue *getWorkQueue() { return &wq; }
    IOReturn getCOUNTRY_CODE(OSObject *, apple80211_country_code_data *out) {
        memcpy(out->cc, effectiveCC, 3);
        return kIOReturnSuccess;
    }
    void postMessage(void *, uint32_t code, const void *, size_t, bool) {
        ctrlMessages.push_back(code);
    }
};

struct AirportItlwmSkywalkInterface : OSObject {
    struct CountryUpdate {
        AirportItlwmSkywalkInterface *interface;
        AirportItlwm *controller;
        IOCommandGate *gate;
        IO80211WorkQueue *queue;
        thread_call_t call;
        uint64_t generation;
        uint64_t readSerial;
        bool channelComplete;
    };
    unsigned refs = 1;
    HalService hal;
    HalService *fHalService = &hal;
    AirportItlwm owner;
    AirportItlwm *instance = &owner;
    bool wclStopping = false;
    bool wclBssValid = false, wclLinkIndicated = false;
    bool scanPending = false, scanDeferred = false, scanCompleted = false, scanSkipCompletion = false;
    struct TimerStub { void setTimeoutMS(int) {} } scanSourceObj;
    TimerStub *scanSource = &scanSourceObj;
    bool joinPending = false, joinDeferred = false;
    bool assocNotified = false, firstBeaconNotified = false, portAuthorized = false;
    bool wclRoamLock = false, wclRealTimeMode = false;
    uint8_t joinBSSID[6] = {};
    uint8_t wclBeaconInfo[0x808] = {};
    uint32_t wclAssociatedBeacons = 0, wclLqmBeacons = 0, wclLqmReportedBeacons = 0;
    uint64_t wclCountryGeneration = 0;
    uint64_t wclChannelReadSerial = 0;
    uint64_t wclCountryReloadPending = 0;
    std::vector<unsigned> netIfMessages;
    bool autoReloadOn11 = true;

    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    void clearWCLPMKSA() {}
    void finishWCLScan(IOReturn) { scanPending = scanDeferred = false; }
    void finishWCLJoin(uint16_t, uint16_t, IOReturn) { joinPending = joinDeferred = false; }
    void resumeWCLJoin() {}
    void resumeWCLScan() {}
    void updateWCLLinkQuality(bool = false) {}
    void completeWCLScan() {}
    void publishWCLBeacon(const ieee80211_node *, const uint8_t *, size_t, bool = false) { wclBssValid = true; }
    IOReturn getRSSI(apple80211_rssi_data *r) { r->aggregate_rssi = -50; return kIOReturnSuccess; }
    static IOReturn wclCommand(OSObject *, void *, void *, void *, void *) { return kIOReturnSuccess; }
    static void wclCountryUpdateThread(void *arg, void *) {
        auto *u = static_cast<CountryUpdate *>(arg);
        wclCountryUpdateGated(nullptr, u, nullptr, nullptr, nullptr);
        u->interface->release();
        u->controller->release();
        u->gate->release();
        u->queue->release();
        IOFree(u, sizeof(*u));
    }

    void postMessage(unsigned code, void *data, size_t size, bool sendToWcl) {
        assert(!data && !size);
        netIfMessages.push_back(code);
        if (code == APPLE80211_M_COUNTRY_CODE_CHANGED && sendToWcl && autoReloadOn11) {
            AirportWCL::ChannelInfo info = {};
            getWCL_CHANNELS_INFO(reinterpret_cast<apple80211ChannelInfo *>(&info));
        }
    }

    void requestAWDLCountryResync();
    void deferWCLCountryUpdate(bool channelComplete = false, bool force = false);
    static IOReturn wclCountryUpdateGated(OSObject *, void *, void *, void *, void *);
    IOReturn getWCL_CHANNELS_INFO(apple80211ChannelInfo *);
    void handleWCLAvailability(bool ready);
    void handleWCLEvent(int code, void *data);
};

"""
            + wcl_defs
            + r"""

static void drainCalls() {
    while (!gCalls.empty()) {
        auto batch = gCalls;
        gCalls.clear();
        for (auto &c : batch)
            c.fn(c.arg, nullptr);
    }
}

int main() {
    AirportItlwmSkywalkInterface s;
    AirportWCL::countryDeduplicatorFor(&s).reset();
    s.hal.ic.ic_chan_active[6] = true;
    s.hal.ic.ic_chan_active[48] = true;
    s.hal.ic.ic_channels[48].five = true;
    s.hal.ic.ic_chan_active[149] = true;
    s.hal.ic.ic_channels[149].five = true;

    // 1. Cold boot in world '00': DriverAvailable(true) does NOT emit country resync.
    s.handleWCLEvent(IEEE80211_EVT_DRIVER_READY, nullptr);
    drainCalls();
    assert(s.netIfMessages.empty());
    assert(s.owner.awdlObj.events.empty());

    // 2. MAC-reconfig reset race:
    //    DRIVER_RESET_BEGIN -> iwx_init_regulatory restores 'CN' BEFORE DRIVER_READY ->
    //    handleWCLAvailability(true) hits consumeMacReconfiguration early-return and MUST resync!
    s.hal.ic.ic_wcl_mac_reconfig = true;
    s.handleWCLEvent(IEEE80211_EVT_DRIVER_RESET_BEGIN, nullptr);
    assert(s.owner.awdlObj.resetCount == 1);

    memcpy(s.hal.info.fwCC, "CN", 3);
    memcpy(s.owner.effectiveCC, "CN", 3);
    s.owner.awdlObj.ready = true;
    s.owner.awdlObj.tracker.noteEnableTransition();

    // Firmware fires COUNTRY_CODE_UPDATE before DRIVER_READY:
    s.handleWCLEvent(IEEE80211_EVT_COUNTRY_CODE_UPDATE, nullptr);
    // Synchronous latch: wclCountryReloadPending MUST already equal wclCountryGeneration!
    assert(s.wclCountryReloadPending == s.wclCountryGeneration && s.wclCountryReloadPending != 0);
    // Even if the pre-ready async thread ran before DRIVER_READY, needsReadyResync stays set!
    drainCalls();
    assert(AirportWCL::countryDeduplicatorFor(&s).needsReadyResync);

    s.netIfMessages.clear();
    s.owner.awdlObj.events.clear();
    // Now DRIVER_READY arrives on the consumeMacReconfiguration early-return path:
    s.handleWCLEvent(IEEE80211_EVT_DRIVER_READY, nullptr);
    assert(!s.hal.ic.ic_wcl_mac_reconfig);
    assert(!gCalls.empty());
    drainCalls();
    assert((s.netIfMessages == std::vector<unsigned>{APPLE80211_M_COUNTRY_CODE_CHANGED}));
    assert((s.owner.awdlObj.events == std::vector<unsigned>{
        APPLE80211_M_COUNTRY_CODE_CHANGED, AirportWCL::ChannelSpecQueryCompleted}));
    assert(s.owner.awdlObj.tracker.notifiedCountry[0] == 'C' &&
           s.owner.awdlObj.tracker.notifiedCountry[1] == 'N');

    // A second DRIVER_READY without reset does NOT spam country updates:
    s.netIfMessages.clear();
    s.owner.awdlObj.events.clear();
    s.handleWCLEvent(IEEE80211_EVT_DRIVER_READY, nullptr);
    drainCalls();
    assert(s.netIfMessages.empty() && s.owner.awdlObj.events.empty());

    // 3. Normal wake/toggle path: resync runs AFTER DriverAvailable(true) is posted!
    s.owner.ctrlMessages.clear();
    s.netIfMessages.clear();
    s.owner.awdlObj.events.clear();
    s.handleWCLEvent(IEEE80211_EVT_DRIVER_STOPPED, nullptr);
    assert(s.owner.awdlObj.resetCount == 2);
    assert(s.owner.awdlObj.tracker.notifiedCountry[0] == '\0');
    // iwx_init_regulatory restores CN before DRIVER_READY, but its async task hasn't run yet:
    s.handleWCLEvent(IEEE80211_EVT_COUNTRY_CODE_UPDATE, nullptr);
    assert(s.wclCountryReloadPending == s.wclCountryGeneration);
    // Suppose IOC 449 runs BEFORE wclCountryUpdateGated(false) executes:
    AirportWCL::ChannelInfo earlyInfo = {};
    assert(s.getWCL_CHANNELS_INFO(reinterpret_cast<apple80211ChannelInfo *>(&earlyInfo)) == kIOReturnSuccess);
    assert(!memcmp(earlyInfo.country, "CN", 2));
    // Synchronous latch ensured completion was queued even before wclCountryUpdateGated(false)!
    assert(gCalls.size() == 2);
    // Now DRIVER_READY arrives:
    s.owner.ctrlMessages.clear();
    s.handleWCLEvent(IEEE80211_EVT_DRIVER_READY, nullptr);
    assert(s.owner.ctrlMessages.size() >= 2 &&
           s.owner.ctrlMessages.back() == AirportWCL::DriverAvailable);
    drainCalls();
    assert(!s.netIfMessages.empty());
    assert(s.owner.awdlObj.events.size() >= 2 &&
           s.owner.awdlObj.events[s.owner.awdlObj.events.size() - 2] == APPLE80211_M_COUNTRY_CODE_CHANGED &&
           s.owner.awdlObj.events.back() == AirportWCL::ChannelSpecQueryCompleted);

    // 4. AWDL disabled during country delivery: tracker MUST NOT latch until AWDL is ready!
    s.owner.awdlObj.ready = false;
    s.owner.awdlObj.tracker.reset();
    s.owner.awdlObj.events.clear();
    s.requestAWDLCountryResync();
    drainCalls();
    assert((s.owner.awdlObj.events == std::vector<unsigned>{
        APPLE80211_M_COUNTRY_CODE_CHANGED, AirportWCL::ChannelSpecQueryCompleted}));
    assert(s.owner.awdlObj.tracker.notifiedCountry[0] == '\0');

    // Once AWDL is enabled/running, notification latches properly:
    s.owner.awdlObj.ready = true;
    s.owner.awdlObj.tracker.noteEnableTransition();
    s.requestAWDLCountryResync();
    drainCalls();
    assert(s.owner.awdlObj.tracker.notifiedCountry[0] == 'C' &&
           s.owner.awdlObj.tracker.notifiedCountry[1] == 'N' &&
           s.owner.awdlObj.tracker.notifiedEpoch == s.owner.awdlObj.tracker.enableEpoch);

    assert(s.refs == 1 && s.owner.refs == 1 && s.owner.wq.refs == 1 && gGate.refs == 1 && s.owner.awdlObj.refs == 1);
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v256_fix_awdl_cc_enable_and_world_fallback_resync_loop_free(self):
        awdl_defs = "\n\n".join(
            definition("AirportItlwm/AirportItlwmAWDLInterface.cpp", name)
            for name in (
                "AirportItlwmAWDLInterface::noteAWDLCountryNotified",
                "AirportItlwmAWDLInterface::noteAWDLDriverReset",
                "AirportItlwmAWDLInterface::maybeResyncAWDLCountry",
            )
        )
        src = (
            r"""
#include <cassert>
#include <cstdint>
#include <cstring>

#define AIRPORT_WCL 1
#define AIRPORT_TEST_AWDL_COUNTRY_SYNC 1
#define __MAC_15_2 150200
#define __IO80211_TARGET __MAC_15_2
#include "AirportItlwm/WCL/WCL.hpp"

using IOReturn = int;
enum { kIOReturnSuccess = 0 };
struct OSObject {};
struct apple80211_country_code_data { uint32_t version; char cc[3]; };

#define OSDynamicCast(type, ptr) static_cast<type *>(ptr)

struct AirportItlwmSkywalkInterface : OSObject {
    unsigned resyncRequests = 0;
    void requestAWDLCountryResync() { ++resyncRequests; }
};

struct AirportItlwm {
    AirportItlwmSkywalkInterface netIfObj;
    AirportItlwmSkywalkInterface *fNetIf = &netIfObj;
    char countryCC[3] = {'0', '0', '\0'};
    IOReturn getCOUNTRY_CODE(OSObject *, apple80211_country_code_data *out) {
        memcpy(out->cc, countryCC, 3);
        return kIOReturnSuccess;
    }
};

struct RadioStub {
    bool ch149Allowed = true;
    bool awdlChannelAllowed(unsigned ch) const {
        if (ch == 149) return ch149Allowed;
        return ch == 6 || ch == 44 || ch == 48;
    }
};

struct SyncStub {
    uint8_t channels[16] = {};
};

struct AirportItlwmAWDLInterface {
    AirportItlwm *controller = nullptr;
    RadioStub *radio = nullptr;
    SyncStub sync;
    bool requested = false;
    bool running = false;
    bool stopping = false;
    bool sequenceConfigured = false;
    AirportWCL::AWDLCountrySyncTracker countrySync = {};

    AirportItlwm *getController() { return controller; }
    bool isAWDLCountrySyncReady() const { return requested && running && !stopping; }
    void noteAWDLCountryNotified(const char *cc);
    void noteAWDLDriverReset();
    void maybeResyncAWDLCountry(bool worldFallbackSchedule);
};

"""
            + awdl_defs
            + r"""

int main() {
    AirportItlwm owner;
    RadioStub radio;
    AirportItlwmAWDLInterface awdl;
    awdl.controller = &owner;
    awdl.radio = &radio;
    awdl.countrySync.reset();

    const uint8_t world44[16] = {48, 0, 44, 0, 0, 0, 0, 0, 6, 0, 44, 0, 0, 0, 0, 0};
    const uint8_t cn149[16]   = {48, 48, 149, 0, 0, 0, 0, 48, 6, 48, 149, 48, 0, 0, 0, 48};

    // 1. World country '00': never resyncs even when enabled and on (6/44/44).
    awdl.requested = true;
    awdl.running = true;
    awdl.sequenceConfigured = true;
    memcpy(awdl.sync.channels, world44, 16);
    awdl.countrySync.noteEnableTransition();
    awdl.maybeResyncAWDLCountry(false);
    awdl.maybeResyncAWDLCountry(true);
    assert(owner.netIfObj.resyncRequests == 0);

    // 2. Country becomes 'CN' while AWDL was previously not notified:
    //    OFF->ON enable triggers exactly 1 resync, strictly loop-free!
    memcpy(owner.countryCC, "CN", 3);
    awdl.maybeResyncAWDLCountry(false);
    assert(owner.netIfObj.resyncRequests == 1);
    awdl.maybeResyncAWDLCountry(false);
    awdl.maybeResyncAWDLCountry(false);
    assert(owner.netIfObj.resyncRequests == 1);

    // 3. 44-only world-fallback schedule installed while CN + Ch149 allowed:
    //    triggers exactly 1 bounded fallback resync, strictly loop-free!
    awdl.maybeResyncAWDLCountry(true);
    assert(owner.netIfObj.resyncRequests == 2);
    awdl.maybeResyncAWDLCountry(true);
    awdl.maybeResyncAWDLCountry(true);
    assert(owner.netIfObj.resyncRequests == 2);

    // 4. Healthy wake with Ch 149 already in sync.channels:
    //    latches CN and triggers 0 redundant resyncs!
    awdl.countrySync.noteEnableTransition();
    memcpy(awdl.sync.channels, cn149, 16);
    awdl.maybeResyncAWDLCountry(false);
    awdl.maybeResyncAWDLCountry(true);
    assert(owner.netIfObj.resyncRequests == 2);
    assert(awdl.countrySync.notifiedCountry[0] == 'C' &&
           awdl.countrySync.notifiedCountry[1] == 'N' &&
           awdl.countrySync.notifiedEpoch == awdl.countrySync.enableEpoch);

    // 5. Non-149 region (e.g., DE where Ch 149 is disallowed):
    //    world-fallback 44-only schedule check does NOT fire!
    memcpy(owner.countryCC, "DE", 3);
    radio.ch149Allowed = false;
    memcpy(awdl.sync.channels, world44, 16);
    awdl.maybeResyncAWDLCountry(true);
    assert(owner.netIfObj.resyncRequests == 2);
    // Enable sync still fires once for the new country 'DE':
    awdl.maybeResyncAWDLCountry(false);
    assert(owner.netIfObj.resyncRequests == 3);
    awdl.maybeResyncAWDLCountry(false);
    assert(owner.netIfObj.resyncRequests == 3);

    // 6. Driver reset clears latches and allows 1 clean resync when AWDL is running:
    memcpy(owner.countryCC, "CN", 3);
    radio.ch149Allowed = true;
    awdl.noteAWDLDriverReset();
    awdl.requested = false;
    awdl.running = false;
    awdl.noteAWDLCountryNotified("CN"); // ignored while disabled!
    assert(awdl.countrySync.notifiedCountry[0] == '\0');
    awdl.requested = true;
    awdl.running = true;
    awdl.countrySync.noteEnableTransition();
    awdl.maybeResyncAWDLCountry(false);
    assert(owner.netIfObj.resyncRequests == 4);
    awdl.maybeResyncAWDLCountry(false);
    assert(owner.netIfObj.resyncRequests == 4);
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v256_fix_txba_paused_stall_and_cross_domain_ch6_non_park(self):
        txba_defs = "\n\n".join(
            definition("itlwm/hal_iwx/ItlIwxAWDL.cpp", "ItlIwx::" + fn)
            for fn in ("serviceAWDLTXBlockAck", "setAWDLTXWindow")
        )
        src = (
            r"""
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstring>

#define AIRPORT_HAVE_AWDL_LOCAL_5GHZ 1
#define IWX_INVALID_QUEUE 0xffffU
#define IWX_TLC_MNG_MODE_HT 1
#define IWX_TLC_MNG_MODE_VHT 2
#define IWX_TLC_MNG_CH_WIDTH_20MHZ 0
#define IWX_TLC_MNG_CH_WIDTH_40MHZ 1
#define IWX_TLC_MNG_CH_WIDTH_80MHZ 2
#define IWX_TLC_MNG_CFG_FLAGS_LDPC_MSK (1U << 0)
#define IWX_TLC_MNG_CFG_FLAGS_STBC_MSK (1U << 1)
#define IWX_FW_CMD_ID_AND_COLOR(id, color) (((id) & 0xffffU) | (((color) & 0xffffU) << 16))
#define IEEE80211_S_RUN 4

#include "AirportItlwm/AWDL/PeerState.hpp"
#include "AirportItlwm/AWDL/RadioState.hpp"

struct Loop { bool inGate() const { return true; } };
struct iwx_tx_ring { int cur = 0; int queued = 0; };
struct ieee80211_channel {};
struct iwx_phy_ctxt { ieee80211_channel *channel = nullptr; };
struct ieee80211_node {};
struct iwx_node {
    ieee80211_node in_ni;
    uint32_t in_id = 0, in_color = 1;
    iwx_phy_ctxt *in_phyctxt = nullptr;
};
struct ieee80211com {
    int ic_state = IEEE80211_S_RUN;
    ieee80211_node *ic_bss = nullptr;
};
struct iwx_softc {
    ieee80211com sc_ic;
    int ns_nstate = IEEE80211_S_RUN;
    iwx_tx_ring txq[31] = {};
};

static uint64_t gNowUS = 10000000ULL;

struct ItlIwx {
    iwx_softc com = {};
    iwx_node bss = {};
    iwx_phy_ctxt phy = {};
    ieee80211_channel infraCh = {};
    Loop loop;
    uint64_t dmaEpoch = 1;
    uint8_t awdlMinRateMbps = 6;
    AirportAWDL::RadioState awdlRadio = {};
    AirportAWDL::BlockAckState awdlBA = {};
    AirportAWDL::PeerTable awdlPeers = {};
    struct { uint16_t channel; uint64_t seenUS; } awdlLocal5GHz[4] = {};
    bool ch149Allowed = true;
    unsigned flushes = 0;
    unsigned peerRemovals = 0;
    unsigned rateConfigs = 0;

    ItlIwx() {
        phy.channel = &infraCh;
        bss.in_phyctxt = &phy;
        com.sc_ic.ic_bss = &bss.in_ni;
        awdlRadio.ready = true;
        awdlRadio.listener = true;
        awdlRadio.binding = true;
        awdlRadio.channel = 6;
    }

    Loop *getMainWorkLoop() { return &loop; }
    static uint64_t awdlRadioNow() { return gNowUS; }
    bool awdlChannelAllowed(uint16_t ch, uint8_t = 20) const {
        if (ch == 149) return ch149Allowed;
        return ch == 6 || ch == 44 || ch == 48;
    }
    int iwx_tvqm_enable_txq(iwx_softc *, int, int, uint32_t, uint8_t, IwxTxQueueSetup *) { return 4; }
    int addAWDLBlockAckPeer(unsigned, const uint8_t *) { return 0; }
    int configureAWDLTXStation(bool enable, bool pause) {
        awdlRadio.blockAckTX.enabled = enable;
        awdlRadio.blockAckTX.paused = pause;
        return 0;
    }
    int configureAWDLTXRates() {
        ++rateConfigs;
        auto &o = awdlRadio.blockAckTX;
        o.mcs = 0xff; o.mcs2 = 0xff; o.antenna = 3; o.widthMHz = 20;
        o.tlcMode = awdlRadio.channel > 14 ? IWX_TLC_MNG_MODE_VHT : IWX_TLC_MNG_MODE_HT;
        o.sgiMask = 0; o.tlcFlags = 0; o.floorMbps = awdlMinRateMbps;
        return 0;
    }
    uint8_t awdlTXMcs(uint64_t, unsigned = 0) const { return 0xff; }
    uint8_t awdlTXAntenna() const { return 3; }
    uint8_t awdlTXWidth(uint64_t) const { return 20; }
    int iwx_flush_sta_tids(iwx_softc *, uint8_t, uint16_t) {
        ++flushes;
        if (awdlRadio.blockAckTX.configured)
            com.txq[awdlRadio.blockAckTX.queue].queued = 0;
        return 0;
    }
    void requestAWDLBlockAckEnd(uint8_t, unsigned) {}
    int removeAWDLBlockAckPeer(unsigned idx) {
        ++peerRemovals;
        awdlBA.peers[idx] = {};
        awdlRadio.blockAckTX = {};
        return 0;
    }
    void stopAWDLRadio() {}

    void serviceAWDLTXBlockAck();
    int setAWDLTXWindow(uint64_t (*)(const void *, uint64_t), const void *);
};

"""
            + txba_defs
            + r"""

static void setupAgreedTXBA(ItlIwx &d, const uint8_t peerAddr[6], bool paused, int queued) {
    using AirportAWDL::BlockAckState;
    using AirportAWDL::TXBlockAckQueue;
    auto &tx = d.awdlRadio.blockAckTX;
    tx = {};
    tx.phase = TXBlockAckQueue::Agreed;
    tx.configured = true;
    tx.queue = 4;
    tx.station = BlockAckState::FirstStation;
    tx.tid = 0;
    tx.epoch = d.dmaEpoch;
    tx.cookie = 7;
    tx.enabled = true;
    tx.paused = paused;
    tx.lastProgressUS = gNowUS;
    tx.lastDataUS = gNowUS;
    memcpy(tx.peer, peerAddr, 6);
    d.com.txq[4].queued = queued;
    d.awdlBA.peers[0] = {};
    d.awdlBA.peers[0].station = BlockAckState::FirstStation;
    memcpy(d.awdlBA.peers[0].address, peerAddr, 6);
    auto &p = d.awdlPeers.peers[0];
    p = {};
    p.occupied = true;
    memcpy(p.address, peerAddr, 6);
    p.lastSeenUS = gNowUS;
    p.haveSequence = true;
    p.sequence.count = 16;
    for (unsigned i = 0; i < 16; ++i) p.sequence.channel[i] = (i == 8) ? 6 : ((i == 2 || i == 10) ? 149 : 0);
}

static uint64_t openWindowEnd(const void *, uint64_t now) { return now + 30000ULL; }

int main() {
    using AirportAWDL::TXBlockAckQueue;
    const uint8_t peerAddr[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x01};

    // 1. Paused TXBA with 6 queued frames + peer still observed:
    //    stays Agreed at 3.9 s, retires at 4.0 s (releasePeer == false, flushes queued frames!).
    {
        gNowUS = 10000000ULL;
        ItlIwx d;
        setupAgreedTXBA(d, peerAddr, true, 6);
        gNowUS += 3900000ULL;
        d.awdlPeers.peers[0].lastSeenUS = gNowUS;
        d.serviceAWDLTXBlockAck();
        assert(d.awdlRadio.blockAckTX.phase == TXBlockAckQueue::Agreed);
        assert(d.awdlRadio.blockAckTXStats.retireStalls == 0);

        gNowUS += 100000ULL; // 4.0 s total paused stall
        d.awdlPeers.peers[0].lastSeenUS = gNowUS;
        d.serviceAWDLTXBlockAck();
        assert(d.awdlRadio.blockAckTXStats.retireStalls == 1);
        assert(d.flushes == 1 && d.com.txq[4].queued == 0);
        assert(d.awdlRadio.blockAckTX.phase == TXBlockAckQueue::Retiring &&
               !d.awdlRadio.blockAckTX.releasePeer);
    }

    // 2. Paused TXBA with 6 queued frames + vanished/expired peer:
    //    retires at 2.0 s with releasePeer == true and removes peer cleanly!
    {
        gNowUS = 30000000ULL;
        ItlIwx d;
        setupAgreedTXBA(d, peerAddr, true, 6);
        d.awdlPeers.peers[0].occupied = false; // peer gone
        gNowUS += 1900000ULL;
        d.serviceAWDLTXBlockAck();
        assert(d.awdlRadio.blockAckTX.phase == TXBlockAckQueue::Agreed);

        gNowUS += 100000ULL; // 2.0 s with peer gone
        d.serviceAWDLTXBlockAck();
        assert(d.awdlRadio.blockAckTXStats.retireStalls == 1);
        assert(d.flushes == 1 && d.com.txq[4].queued == 0);
        assert(d.peerRemovals == 1);
        assert(d.awdlRadio.blockAckTX.phase == TXBlockAckQueue::Idle);
    }

    // 3. Cross-domain Ch 6 non-parking vs shared-5 GHz parking in setAWDLTXWindow:
    {
        gNowUS = 50000000ULL;
        ItlIwx d;
        setupAgreedTXBA(d, peerAddr, true, 6);
        // Local visited Ch 44 (e.g. world/EU 6/44/44), peer only has Ch 149 -> NO shared 5 GHz!
        d.awdlLocal5GHz[0] = {44, gNowUS - 100000ULL};
        d.awdlRadio.channel = 6;
        assert(d.setAWDLTXWindow(openWindowEnd, nullptr) == 0);
        assert(!d.awdlRadio.blockAckTX.paused && d.awdlRadio.blockAckTX.windowEndUS == gNowUS + 30000ULL);

        // Now local visits Ch 149 (shared 5 GHz with peer!) -> Ch 6 DOES park TXBA!
        d.awdlLocal5GHz[1] = {149, gNowUS};
        assert(d.setAWDLTXWindow(openWindowEnd, nullptr) == 0);
        assert(d.awdlRadio.blockAckTX.paused && d.awdlRadio.blockAckTX.windowEndUS == 0);
    }
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v256_fix_infra_ul_classify_tids_byte_cnt_and_tx_ba_stall_watchdog(self):
        classify_src = definition("itl80211/openbsd/net80211/ieee80211_output.c", "ieee80211_classify")
        trigger_src = definition("itl80211/openbsd/net80211/ieee80211_node.c", "ieee80211_node_trigger_addba_req")
        tx_src = definition("itlwm/hal_iwx/ItlIwx.cpp", "ItlIwx::iwx_tx")
        self.assertIn("const uint16_t byteCount = rawQueue < 0 ? uint16_t(totlen + (hwCcmp ? 16U : 0U) + 4U) : uint16_t(totlen);", tx_src)
        self.assertIn("iwx_tx_update_byte_tbl(sc, ring, idx, byteCount, num_tbs);", tx_src)

        iwx_defs = "\n\n".join(
            definition("itlwm/hal_iwx/ItlIwx.cpp", "ItlIwx::" + fn)
            for fn in (
                "iwx_tvqm_alloc_txq",
                "iwx_free_sta_tx_queues",
                "iwx_tx_ring_set_ba_marks",
                "iwx_tx_ring_reset_marks",
                "iwx_sta_tx_agg",
                "iwx_check_tx_ba_stalls",
                "iwx_ba_task",
                "iwx_ampdu_tx_prepare",
                "iwx_ampdu_tx_start",
                "iwx_ampdu_tx_stop",
            )
        )
        harness = r"""
#include <algorithm>
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <vector>

#define AIRPORT_HAVE_STA0_TX_AGG 1
#define IWX_STA_TX_AGG_SUPPORT 1
#define XYLog(...) ((void)0)
#define DPRINTF(x) ((void)0)
#define DEVNAME(sc) "iwx0"
#define htole16(x) uint16_t(x)
#define htole32(x) uint32_t(x)
#define le16toh(x) uint16_t(x)
#define le32toh(x) uint32_t(x)
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define nitems(a) (sizeof(a) / sizeof((a)[0]))
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define min(a, b) ((a) < (b) ? (a) : (b))
#define container_of(p, t, m) reinterpret_cast<t *>(reinterpret_cast<uint8_t *>(p) - offsetof(t, m))
#define IC2IFP(ic) (&(ic)->ic_if)

using u_int8_t = uint8_t;
using u_int16_t = uint16_t;
using u8 = uint8_t;
using __le16 = uint16_t;
using __le32 = uint32_t;
using IOReturn = int;
struct OSObject {};

enum {
    EDCA_AC_BE = 0,
    ETHERTYPE_IP = 0x0800,
    ETHERTYPE_IPV6 = 0x86dd,
    IPTOS_PREC_PRIORITY = 0x20,
    IPTOS_PREC_IMMEDIATE = 0x40,
    IPTOS_PREC_FLASH = 0x60,
    IPTOS_PREC_FLASHOVERRIDE = 0x80,
    IPTOS_PREC_CRITIC_ECP = 0xa0,
    IPTOS_PREC_INTERNETCONTROL = 0xc0,
    IPTOS_PREC_NETCONTROL = 0xe0,
    IEEE80211_F_QOS = 1 << 0,
    IEEE80211_M_STA = 1,
    IEEE80211_S_RUN = 4,
    IEEE80211_BA_MAX_WINSZ = 64,
    IEEE80211_BA_INIT = 0,
    IEEE80211_BA_REQUESTED = 1,
    IEEE80211_BA_AGREED = 2,
    IEEE80211_CATEG_BA = 3,
    IEEE80211_ACTION_ADDBA_REQ = 0,
    IEEE80211_ACTION_DELBA = 2,
    IEEE80211_REASON_TIMEOUT = 39,
    IEEE80211_REASON_UNSPECIFIED = 1,
    IEEE80211_STATUS_UNSPECIFIED = 1,
    kIOReturnSuccess = 0
};

using caddr_t = char *;
static int splnet() { return 1; }
static void splx(int) {}

// FIRMWARE

struct ether_header { uint8_t ether_dhost[6], ether_shost[6]; uint16_t ether_type; };
struct ip { uint8_t ip_hl:4, ip_v:4; uint8_t ip_tos; };
struct ip6_hdr { uint32_t ip6_flow; };
static uint16_t swap16(uint16_t v) { return uint16_t((v >> 8) | (v << 8)); }
static uint32_t swap32(uint32_t v) {
    return ((v & 0xffU) << 24) | ((v & 0xff00U) << 8) | ((v >> 8) & 0xff00U) | ((v >> 24) & 0xffU);
}
#ifndef htons
#define htons(x) swap16(x)
#endif
#ifndef ntohl
#define ntohl(x) swap32(x)
#endif

struct Mbuf {
    std::vector<uint8_t> bytes;
};
using mbuf_t = Mbuf *;
static size_t mbuf_len(mbuf_t m) { return m->bytes.size(); }
static int mbuf_copydata(mbuf_t m, size_t off, size_t len, caddr_t dst) {
    if (!m || off + len > m->bytes.size()) return EINVAL;
    memcpy(dst, m->bytes.data() + off, len);
    return 0;
}
#define mtod(m, t) reinterpret_cast<t>((m)->bytes.data())

struct CTimeout {
    uint64_t deadlineMS = 0;
    bool pending = false;
};
static uint64_t nowMS = 1000;
static void getmicrouptime(struct timeval *tv) {
    tv->tv_sec = long(nowMS / 1000ULL);
    tv->tv_usec = int((nowMS % 1000ULL) * 1000ULL);
}
static void timeout_del(CTimeout **t) { if (*t) (*t)->pending = false; }
static bool timeout_pending(CTimeout **t) { return *t && (*t)->pending; }
static int timeout_add_msec(CTimeout **t, int ms) {
    if (!*t) *t = new CTimeout;
    (*t)->deadlineMS = nowMS + uint64_t(ms);
    (*t)->pending = true;
    return 1;
}
static int timeout_add_sec(CTimeout **t, int sec) { return timeout_add_msec(t, sec * 1000); }

struct ieee80211_node;
struct ieee80211com;
struct ieee80211_tx_ba {
    ieee80211_node *ba_ni = nullptr;
    int ba_state = IEEE80211_BA_INIT;
    uint8_t ba_token = 0;
    int ba_timeout_val = 0;
    CTimeout *ba_to = nullptr;
    uint16_t ba_winsize = 64, ba_winstart = 0, ba_winend = 0, ba_params = 0;
};
struct ieee80211_rx_ba {
    ieee80211_node *ba_ni = nullptr;
    int ba_state = IEEE80211_BA_INIT;
    int ba_timeout_val = 0;
    uint16_t ba_winsize = 0, ba_winstart = 0;
    CTimeout *ba_to = nullptr, *ba_gap_to = nullptr;
};
struct ieee80211_node {
    ieee80211com *ni_ic = nullptr;
    uint16_t ni_qos_txseqs[16] = {};
    int ni_addba_req_intval[16] = {1, 1, 1, 1, 1, 1, 1, 1};
    CTimeout *ni_addba_req_to[16] = {};
    ieee80211_tx_ba ni_tx_ba[16] = {};
    ieee80211_rx_ba ni_rx_ba[16] = {};
};
struct _ifnet { void *if_softc = nullptr; };
struct ieee80211com {
    _ifnet ic_if;
    void *ic_softc = nullptr;
    uint32_t ic_flags = IEEE80211_F_QOS;
    int ic_opmode = IEEE80211_M_STA;
    int ic_state = IEEE80211_S_RUN;
    ieee80211_node *ic_bss = nullptr;
    struct { unsigned is_ht_tx_ba_agreements = 0; } ic_stats;
};
struct iwx_node {
    ieee80211_node in_ni;
    uint32_t in_id = 0, in_color = 1;
};
struct task {};
static int systq_dummy = 0;
static int *systq = &systq_dummy;

struct iwx_tid_data {
    uint16_t seq_number, next_reclaimed, qid, ssn, next_ssn;
    uint8_t agg_awaiting_resp;
    uint64_t agg_progress_us;
};
struct iwx_ba_task_data { uint32_t start_tidmask, enable_tidmask, stop_tidmask, fallback_tidmask; };
struct iwx_tx_ring {
    unsigned ring_count = 0;
    int qid = IWX_INVALID_QUEUE, cur = 0, tail = 0, queued = 0;
    int low_mark = 192, hi_mark = 224;
    bool dynamicallyAllocated = false;
};
struct IwxTxQueueSetup { uint32_t writePointer = 0; };
struct iwx_softc {
    ieee80211com sc_ic;
    int sc_generation = 1;
    int sc_device_family = IWX_DEVICE_FAMILY_22000;
    uint32_t sc_flags = IWX_FLAG_STA_ACTIVE;
    int ns_nstate = IEEE80211_S_RUN;
    int first_data_qid = 1;
    unsigned sc_rx_ba_sessions = 0;
    task ba_task;
    iwx_ba_task_data ba_rx = {}, ba_tx = {};
    iwx_tid_data sc_tid_data[IWX_MAX_TID_COUNT + 1] = {};
    uint16_t sc_tx_agg_tidmask = 0;
    uint16_t sc_tx_agg_fallback_tidmask = 0;
    uint32_t sc_tx_agg_stall_fallbacks = 0;
    iwx_tx_ring txq[31] = {};
};

static unsigned gAccepts = 0, gRefuses = 0, gDelbas = 0, gAddbaReqs = 0;
static void ieee80211_addba_resp_accept(ieee80211com *, ieee80211_node *ni, uint8_t tid) {
    ++gAccepts;
    ni->ni_tx_ba[tid].ba_state = IEEE80211_BA_AGREED;
}
static void ieee80211_addba_resp_refuse(ieee80211com *, ieee80211_node *ni, uint8_t tid, uint16_t) {
    ++gRefuses;
    ni->ni_tx_ba[tid].ba_state = IEEE80211_BA_INIT;
}
static void ieee80211_delba_request(ieee80211com *, ieee80211_node *ni, uint16_t, uint8_t, uint8_t tid) {
    ++gDelbas;
    ni->ni_tx_ba[tid].ba_state = IEEE80211_BA_INIT;
}
static int IEEE80211_SEND_ACTION(ieee80211com *, ieee80211_node *, int, int action, int) {
    if (action == IEEE80211_ACTION_ADDBA_REQ) ++gAddbaReqs;
    return 0;
}

struct Loop { bool inGate() const { return true; } };
struct Gate {
    IOReturn runAction(IOReturn (*fn)(OSObject *, void *, void *, void *, void *), void *arg) {
        return fn(nullptr, arg, nullptr, nullptr, nullptr);
    }
};

struct ItlIwx {
    iwx_softc com = {};
    iwx_node bss = {};
    Loop loop;
    Gate gate;
    struct {
        bool ownsQueue(unsigned) const { return false; }
        struct { bool ownsQueue(unsigned) const { return false; } } blockAckTX;
    } awdlRadio;
    unsigned taskSchedules = 0, tidFlushes = 0;
    std::vector<struct iwx_add_sta_cmd> addStaCmds;

    ItlIwx() {
        com.sc_ic.ic_softc = &com;
        com.sc_ic.ic_if.if_softc = &com;
        bss.in_ni.ni_ic = &com.sc_ic;
        com.sc_ic.ic_bss = &bss.in_ni;
        for (auto &td : com.sc_tid_data) td.qid = IWX_INVALID_QUEUE;
    }
    ~ItlIwx() {
        for (auto *to : bss.in_ni.ni_addba_req_to) delete to;
        for (auto &ba : bss.in_ni.ni_tx_ba) delete ba.ba_to;
    }

    Loop *getMainWorkLoop() { return &loop; }
    Gate *getMainCommandGate() { return &gate; }
    int iwx_nic_lock(iwx_softc *) { return 1; }
    void iwx_nic_unlock(iwx_softc *) {}
    void iwx_add_task(iwx_softc *, int *, task *) { ++taskSchedules; }
    int iwx_sta_rx_agg(iwx_softc *, ieee80211_node *, uint8_t, uint16_t, uint16_t, int, int) { return 0; }
    int iwx_flush_sta_tids(iwx_softc *, uint8_t, uint16_t) { ++tidFlushes; return 0; }
    void iwx_clear_oactive(iwx_softc *, iwx_tx_ring *) {}
    void iwx_reset_tx_ring(iwx_softc *, iwx_tx_ring *r) { r->queued = r->cur = r->tail = 0; }
    void iwx_free_tx_ring(iwx_softc *, iwx_tx_ring *r) { r->dynamicallyAllocated = false; r->ring_count = 0; r->qid = IWX_INVALID_QUEUE; }
    int iwx_tvqm_enable_txq(iwx_softc *sc, int, int, uint32_t size, uint8_t, IwxTxQueueSetup *res) {
        const int q = 5;
        sc->txq[q].qid = q;
        sc->txq[q].ring_count = size;
        sc->txq[q].dynamicallyAllocated = true;
        if (res) res->writePointer = 0;
        return q;
    }
    int iwx_send_cmd_pdu_status(iwx_softc *, uint32_t id, uint16_t len, const void *data, uint32_t *status) {
        assert(id == IWX_ADD_STA && len == sizeof(struct iwx_add_sta_cmd));
        addStaCmds.push_back(*static_cast<const struct iwx_add_sta_cmd *>(data));
        *status = IWX_ADD_STA_SUCCESS;
        return 0;
    }

    int iwx_tvqm_alloc_txq(iwx_softc *, int, int, IwxTxQueueSetup * = nullptr);
    void iwx_free_sta_tx_queues(iwx_softc *);
    static void iwx_tx_ring_set_ba_marks(iwx_tx_ring *, uint16_t);
    static void iwx_tx_ring_reset_marks(iwx_tx_ring *);
    int iwx_sta_tx_agg(iwx_softc *, ieee80211_node *, uint8_t, bool);
    void iwx_check_tx_ba_stalls(iwx_softc *, uint64_t);
    static void iwx_ba_task(void *);
    static int iwx_ampdu_tx_prepare(ieee80211com *, ieee80211_node *, uint8_t);
    static int iwx_ampdu_tx_start(ieee80211com *, ieee80211_node *, uint8_t);
    static void iwx_ampdu_tx_stop(ieee80211com *, ieee80211_node *, uint8_t);
};

// PRODUCTION

static Mbuf makeIPv4(uint8_t tos) {
    Mbuf m;
    m.bytes.assign(sizeof(ether_header) + sizeof(ip), 0);
    auto *eh = reinterpret_cast<ether_header *>(m.bytes.data());
    eh->ether_type = htons(ETHERTYPE_IP);
    auto *iph = reinterpret_cast<ip *>(m.bytes.data() + sizeof(ether_header));
    iph->ip_v = 4;
    iph->ip_hl = 5;
    iph->ip_tos = tos;
    return m;
}

static Mbuf makeIPv6(uint8_t tc) {
    Mbuf m;
    m.bytes.assign(sizeof(ether_header) + sizeof(ip6_hdr), 0);
    auto *eh = reinterpret_cast<ether_header *>(m.bytes.data());
    eh->ether_type = htons(ETHERTYPE_IPV6);
    const uint32_t flow = ntohl(uint32_t(tc) << 20);
    memcpy(m.bytes.data() + sizeof(ether_header), &flow, sizeof(flow));
    return m;
}

int main() {
    ItlIwx d;
    auto *ic = &d.com.sc_ic;
    auto *ni = &d.bss.in_ni;

    // 1. ieee80211_classify maps DSCP/precedence to real 802.11e TIDs (BE->0, BK->1, VI->4, VO->6):
    {
        auto mBE = makeIPv4(0x00), mBK = makeIPv4(0x20), mVI1 = makeIPv4(0x60), mVI2 = makeIPv4(0x80);
        auto mVO1 = makeIPv4(0xa0), mVO2 = makeIPv4(0xc0), mVO3 = makeIPv4(0xe0);
        assert(ieee80211_classify(ic, &mBE) == 0);
        assert(ieee80211_classify(ic, &mBK) == 1);
        assert(ieee80211_classify(ic, &mVI1) == 4);
        assert(ieee80211_classify(ic, &mVI2) == 4);
        assert(ieee80211_classify(ic, &mVO1) == 6);
        assert(ieee80211_classify(ic, &mVO2) == 6);
        assert(ieee80211_classify(ic, &mVO3) == 6);
        // Immediate precedence (0x40) falls through to BE (0):
        auto mImm = makeIPv4(0x40);
        assert(ieee80211_classify(ic, &mImm) == 0);
        // Non-IPv4 returns BE (0):
        auto m6BK = makeIPv6(0x20);
        assert(ieee80211_classify(ic, &m6BK) == 0);
    }

    // 2. 8-TID ADDBA trigger bounds (0..7 work, out-of-range safely ignored):
    for (int tid = 0; tid < 8; ++tid) {
        ieee80211_node_trigger_addba_req(ni, tid);
        assert(timeout_pending(&ni->ni_addba_req_to[tid]));
    }
    ieee80211_node_trigger_addba_req(ni, -1);
    ieee80211_node_trigger_addba_req(ni, 8);
    ieee80211_node_trigger_addba_req(ni, 15);

    // 3. BA window marks helper:
    {
        iwx_tx_ring r;
        r.ring_count = 256;
        ItlIwx::iwx_tx_ring_set_ba_marks(&r, 64);
        assert(r.hi_mark == 56 && r.low_mark == 40);
        ItlIwx::iwx_tx_ring_set_ba_marks(&r, 32);
        assert(r.hi_mark == 24 && r.low_mark == 18);
        ItlIwx::iwx_tx_ring_reset_marks(&r);
        assert(r.hi_mark == 224 && r.low_mark == 192);
    }

    // 4. Station 0 TX BA 1.5 s stall watchdog -> transparent singleton fallback!
    ni->ni_tx_ba[0].ba_state = IEEE80211_BA_REQUESTED;
    assert(ItlIwx::iwx_ampdu_tx_prepare(ic, ni, 0) == EBUSY);
    ItlIwx::iwx_ba_task(&d.com);
    assert(d.com.sc_tid_data[0].qid == 5 && d.com.sc_tid_data[0].agg_awaiting_resp == 1);
    assert(ItlIwx::iwx_ampdu_tx_start(ic, ni, 0) == EBUSY);
    ItlIwx::iwx_ba_task(&d.com);
    assert(d.com.sc_tx_agg_tidmask == 1 && d.com.txq[5].hi_mark == 56 && d.com.txq[5].low_mark == 40);

    // Simulate queued frames with progress at t=1.0s; at t=2.4s (< 1.5s) NO stall fallback:
    d.com.txq[5].queued = 8;
    d.com.sc_tid_data[0].agg_progress_us = 1000000ULL;
    d.iwx_check_tx_ba_stalls(&d.com, 2400000ULL);
    assert(d.com.sc_tx_agg_fallback_tidmask == 0 && d.com.sc_tx_agg_stall_fallbacks == 0);

    // At t=2.5s (>= 1.5s stalled): watchdog flags fallback and schedules ba_task!
    d.iwx_check_tx_ba_stalls(&d.com, 2500000ULL);
    assert(d.com.sc_tx_agg_fallback_tidmask == 1 && d.com.sc_tx_agg_stall_fallbacks == 1);
    assert(d.com.ba_tx.fallback_tidmask == 1);
    ItlIwx::iwx_ba_task(&d.com);
    assert(d.com.sc_tx_agg_tidmask == 0);
    assert(d.addStaCmds.back().tid_disable_tx == 0xffff);
    assert(d.tidFlushes == 1 && gDelbas == 1);
    assert(d.com.txq[5].hi_mark == 224 && d.com.txq[5].low_mark == 192);

    // Further TX agg attempts on TID 0 transparently stay on singleton TVQM (no OTA ADDBA_REQ,
    // tid_disable_tx stays 0xffff, ring marks stay 224/192):
    const unsigned addbaBefore = gAddbaReqs;
    d.com.txq[5].queued = 0;
    ni->ni_tx_ba[0].ba_state = IEEE80211_BA_REQUESTED;
    assert(ItlIwx::iwx_ampdu_tx_prepare(ic, ni, 0) == EBUSY);
    ItlIwx::iwx_ba_task(&d.com);
    assert(gAddbaReqs == addbaBefore);
    assert(d.com.sc_tx_agg_tidmask == 0 && d.com.sc_tid_data[0].agg_awaiting_resp == 0);
    assert(d.com.txq[5].hi_mark == 224 && d.com.txq[5].low_mark == 192);
    assert(ni->ni_tx_ba[0].ba_state == IEEE80211_BA_AGREED);

    // Reassoc / queue teardown clears fallback mask cleanly:
    d.iwx_free_sta_tx_queues(&d.com);
    assert(d.com.sc_tx_agg_fallback_tidmask == 0 && d.com.ba_tx.fallback_tidmask == 0);
    return 0;
}
"""
        prod = "\n\n".join((classify_src, trigger_src, iwx_defs))
        fw = firmware_declarations(("iwx_add_sta_cmd",), harness + "\n" + prod)
        self.compile_run(harness.replace("// FIRMWARE", fw).replace("// PRODUCTION", prod))

    def test_v256_freestanding_kext_abi_zero_cxa_guard(self):
        probe = r"""
#define KERNEL 1
#define AIRPORT_WCL 1
#define __MAC_15_2 150200
#define __IO80211_TARGET __MAC_15_2
#include <stdint.h>
#include <stddef.h>
extern "C" void *memset(void *, int, size_t);
extern "C" void *memcpy(void *, const void *, size_t);
extern "C" int memcmp(const void *, const void *, size_t);
#include "AirportItlwm/WCL/WCL.hpp"

struct MockAWDL {
    AirportWCL::AWDLCountrySyncTracker t;
    void noteAWDLCountryNotified(const char *cc) { t.noteNotified(cc, true); }
    void noteAWDLDriverReset() { t.noteDriverReset(); }
};
struct MockCtrl { MockAWDL *awdlInterface; };
struct MockNetIf {
    int count;
    void deferWCLCountryUpdate(bool, bool) { ++count; }
};

extern "C" int v256_wcl_abi_probe(MockNetIf *netIf, MockCtrl *ctrl, const uint8_t ch[16]) {
    auto &dedup = AirportWCL::countryDeduplicatorFor(netIf);
    dedup.noteDriverReset();
    const bool notify = dedup.shouldNotify("CN", "CN", false);
    dedup.noteWCLPosted();
    const bool ready = dedup.noteDriverReady();
    if (ready) AirportWCL::requestCountryResyncOn(netIf);
    AirportWCL::noteAWDLCountryDeliveredOn(ctrl->awdlInterface, "CN");
    AirportWCL::noteAWDLDriverResetOnController(ctrl);
    const bool fb = ctrl->awdlInterface->t.shouldResyncOnSchedule("CN", ch, true, true);
    return int(notify) + int(ready) + int(fb) + netIf->count;
}
"""
        with tempfile.TemporaryDirectory(prefix="v256-kext-abi-") as td:
            src_path = Path(td) / "probe.cpp"
            obj_path = Path(td) / "probe.o"
            src_path.write_text(probe)
            subprocess.run(
                [
                    "xcrun", "clang++", "-arch", "x86_64", "-mkernel", "-fapple-kext",
                    "-fno-builtin", "-fno-exceptions", "-fno-rtti", "-ffreestanding",
                    "-std=c++14", "-O2", "-c",
                    "-I", str(ROOT),
                    str(src_path), "-o", str(obj_path),
                ],
                check=True,
            )
            nm_out = subprocess.check_output(["nm", "-u", str(obj_path)], text=True)
            for forbidden in ("__cxa_guard_acquire", "__cxa_guard_release", "__cxa_atexit", "__cxa_pure_virtual"):
                self.assertNotIn(forbidden, nm_out)


if __name__ == "__main__":
    unittest.main()
