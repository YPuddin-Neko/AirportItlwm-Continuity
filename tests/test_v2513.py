# SPDX-License-Identifier: GPL-2.0-or-later
import unittest

import test_regressions as support
from test_offline import definition


WCL_HARNESS_PREFIX = r"""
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

enum {
    kIOReturnSuccess = 0,
    kIOReturnBadArgument = 1,
    kIOReturnNotReady = 2,
    kIOReturnNotPermitted = 3,
    kIOReturnOffline = 4,
    kIOReturnError = 5,
};
enum {
    APPLE80211_M_COUNTRY_CODE_CHANGED = 11,
    IEEE80211_CHAN_MAX = 255,
    IEEE80211_CHAN_DFS = 1,
    IEEE80211_CHAN_PASSIVE = 2,
    IEEE80211_FC0_SUBTYPE_BEACON = 0x80,
    IEEE80211_S_INIT = 0,
    IEEE80211_S_SCAN = 1,
};
enum {
    IEEE80211_EVT_COUNTRY_CODE_UPDATE = 1,
    IEEE80211_EVT_DRIVER_RESET_BEGIN = 2,
    IEEE80211_EVT_DRIVER_READY = 3,
    IEEE80211_EVT_DRIVER_STOPPED = 4,
    IEEE80211_EVT_BEACON = 5,
    IEEE80211_EVT_STA_ASSOC_DONE = 6,
    IEEE80211_EVT_STA_DEAUTH = 7,
    IEEE80211_EVT_SCAN_DONE = 8,
};
enum { kMillisecondScale = 1000 };

static uint64_t gNowMS = 1000;
static void clock_interval_to_deadline(uint32_t interval, uint32_t scale, uint64_t *result) {
    assert(scale == kMillisecondScale);
    *result = gNowMS + interval;
}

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

struct ThreadCall {
    void (*fn)(void *, void *);
    void *arg;
    uint64_t deadline;
    bool delayed;
};
using thread_call_t = ThreadCall *;
static std::vector<ThreadCall *> gImmediateCalls;
static std::vector<ThreadCall *> gDelayedCalls;

static thread_call_t thread_call_allocate(void (*fn)(void *, void *), void *arg) {
    return new ThreadCall{fn, arg, 0, false};
}
static void thread_call_enter(thread_call_t call) {
    call->delayed = false;
    gImmediateCalls.push_back(call);
}
static void thread_call_enter_delayed(thread_call_t call, uint64_t deadline) {
    call->delayed = true;
    call->deadline = deadline;
    gDelayedCalls.push_back(call);
}
static void thread_call_free(thread_call_t call) { delete call; }

struct DriverInfo {
    char fwCC[3] = "00";
    const char *getFirmwareCountryCode() const { return fwCC; }
};
struct Hal {
    ieee80211com ic;
    DriverInfo info;
    ieee80211com *get80211Controller() { return &ic; }
    DriverInfo *getDriverInfo() { return &info; }
};

struct IO80211WorkQueue {
    unsigned refs = 1;
    bool gated = true, on = false;
    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    bool inGate() const { return gated; }
    bool onThread() const { return on; }
};

struct IOCommandGate {
    unsigned refs = 1;
    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    using Action = IOReturn (*)(OSObject *, void *, void *, void *, void *);
    IOReturn runAction(Action fn, void *a0 = nullptr, void *a1 = nullptr,
                       void *a2 = nullptr, void *a3 = nullptr) {
        return fn(nullptr, a0, a1, a2, a3);
    }
};
static IOCommandGate gGate;
static IOCommandGate *_fCommandGate = &gGate;

struct MockAWDL {
    unsigned refs = 1;
    bool ready = true;
    std::vector<unsigned> events;
    AirportWCL::AWDLCountrySyncTracker tracker = {};
    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    void postMessage(unsigned code, void *data, size_t size, bool sendToWcl) {
        assert(!data && !size && !sendToWcl);
        events.push_back(code);
    }
    void noteAWDLCountryNotified(const char *cc) { tracker.noteNotified(cc, ready); }
    void noteAWDLDriverReset() { tracker.noteDriverReset(); }
};

struct AirportItlwm {
    unsigned refs = 1;
    IO80211WorkQueue wq;
    MockAWDL awdlObj;
    MockAWDL *awdlInterface = &awdlObj;
    char currentCC[3] = "CN";
    std::vector<unsigned> ctrlMessages;
    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    IO80211WorkQueue *getWorkQueue() { return &wq; }
    IOReturn getCOUNTRY_CODE(OSObject *, apple80211_country_code_data *out) {
        memcpy(out->cc, currentCC, 3);
        return kIOReturnSuccess;
    }
    void postMessage(OSObject *, unsigned code, void *, size_t, bool) {
        ctrlMessages.push_back(code);
    }
};

struct MockScanSource {
    void setTimeoutMS(unsigned) {}
};

class AirportItlwmSkywalkInterface : public OSObject {
public:
    unsigned refs = 1;
    bool wclStopping = false;
    bool scanPending = false, scanCompleted = false, scanSkipCompletion = false, scanDeferred = false;
    MockScanSource *scanSource = nullptr;
    bool joinPending = false, joinDeferred = false;
    bool assocNotified = false, firstBeaconNotified = false, portAuthorized = false;
    bool wclLinkIndicated = false, wclBssValid = false;
    bool wclRoamLock = false, wclRealTimeMode = false;
    uint8_t joinBSSID[6] = {};
    uint8_t wclBeaconInfo[0x808] = {};
    uint32_t wclAssociatedBeacons = 0, wclLqmBeacons = 0, wclLqmReportedBeacons = 0;
    uint64_t wclCountryGeneration = 0, wclChannelReadSerial = 0, wclCountryReloadPending = 0;
    Hal device;
    Hal *fHalService = &device;
    AirportItlwm owner;
    AirportItlwm *instance = &owner;
    std::vector<unsigned> netIfMessages;
    bool autoReloadOn11 = false;

    void retain() { ++refs; }
    void release() { assert(refs > 1); --refs; }
    void requestAWDLCountryResync();
    void handleWCLAvailability(bool ready);
    void handleWCLEvent(int code, void *data);
    IOReturn getWCL_CHANNELS_INFO(apple80211ChannelInfo *data);
    void postMessage(unsigned code, void *data, size_t size, bool sendToWcl) {
        assert(!data && !size);
        netIfMessages.push_back(code);
        if (code == APPLE80211_M_COUNTRY_CODE_CHANGED && sendToWcl && autoReloadOn11) {
            AirportWCL::ChannelInfo info = {};
            getWCL_CHANNELS_INFO(reinterpret_cast<apple80211ChannelInfo *>(&info));
        }
    }
    void finishWCLScan(IOReturn) { scanPending = scanDeferred = false; }
    void finishWCLJoin(uint16_t, uint16_t, IOReturn) { joinPending = joinDeferred = false; }
    void updateWCLLinkQuality(bool = false) {}
    void clearWCLPMKSA() {}
    void resumeWCLJoin() {}
    void resumeWCLScan() {}
    void completeWCLScan() {}
    void publishWCLBeacon(const ieee80211_node *, const uint8_t *, size_t, bool = false) {
        wclBssValid = true;
    }
    IOReturn getRSSI(apple80211_rssi_data *r) {
        r->aggregate_rssi = -50;
        return kIOReturnSuccess;
    }
    static IOReturn wclCommand(OSObject *, void *self, void *, void *code, void *) {
        static_cast<AirportItlwmSkywalkInterface *>(self)->handleWCLEvent(
            static_cast<int>(reinterpret_cast<uintptr_t>(code)), nullptr);
        return kIOReturnSuccess;
    }

private:
    friend struct AirportWCL::Detail::SkywalkAccess;
    struct CountryUpdate {
        AirportItlwmSkywalkInterface *interface;
        AirportItlwm *controller;
        IOCommandGate *gate;
        IO80211WorkQueue *queue;
        thread_call_t call;
        uint64_t generation;
        uint64_t readSerial;
        bool channelComplete;
        bool directAWDLResync;
    };
    void deferWCLCountryUpdate(bool channelComplete = false, bool force = false);
    void deferWCLCountryFallback(uint64_t generation);
    static void wclCountryUpdateThread(void *, void *);
    static IOReturn wclCountryUpdateGated(OSObject *, void *, void *, void *, void *);
};
"""

WCL_DRAIN_HELPERS = r"""
static void drainImmediate() {
    while (!gImmediateCalls.empty()) {
        auto pending = gImmediateCalls;
        gImmediateCalls.clear();
        for (auto *call : pending)
            call->fn(call->arg, nullptr);
    }
}

static void drainDelayed() {
    while (!gDelayedCalls.empty()) {
        auto pending = gDelayedCalls;
        gDelayedCalls.clear();
        for (auto *call : pending)
            call->fn(call->arg, nullptr);
    }
}
"""


def _wcl_production_defs():
    return "\n\n".join(
        definition("AirportItlwm/WCL/WCL.cpp", name)
        for name in (
            "AirportItlwmSkywalkInterface::requestAWDLCountryResync",
            "AirportItlwmSkywalkInterface::deferWCLCountryUpdate",
            "AirportItlwmSkywalkInterface::deferWCLCountryFallback",
            "AirportItlwmSkywalkInterface::wclCountryUpdateThread",
            "AirportItlwmSkywalkInterface::wclCountryUpdateGated",
            "AirportItlwmSkywalkInterface::getWCL_CHANNELS_INFO",
            "AirportItlwmSkywalkInterface::handleWCLAvailability",
            "AirportItlwmSkywalkInterface::handleWCLEvent",
        )
    )


class V2513WCLAWDLCountryPropagationTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v2513_1_direct_awdl_resync_without_ioc449_and_private_access(self):
        src = (
            WCL_HARNESS_PREFIX
            + _wcl_production_defs()
            + WCL_DRAIN_HELPERS
            + r"""
int main() {
    AirportItlwmSkywalkInterface s;
    AirportWCL::countryDeduplicatorFor(&s).reset();
    s.device.ic.ic_chan_active[44] = true;
    s.device.ic.ic_channels[44].five = true;
    s.device.ic.ic_chan_active[149] = true;
    s.device.ic.ic_channels[149].five = true;

    // 1. Country arrives before DRIVER_READY; WCL never calls IOC 449 (hasServedCountry == false).
    //    handleWCLAvailability(true) invokes private deferWCLCountryUpdate via SkywalkAccess
    //    and directAWDLResync delivers [11, 224] directly to AWDL without IOC 449.
    memcpy(s.owner.currentCC, "CN", 3);
    memcpy(s.device.info.fwCC, "CN", 3);
    s.handleWCLEvent(IEEE80211_EVT_COUNTRY_CODE_UPDATE, nullptr);
    drainImmediate();
    drainDelayed();
    s.netIfMessages.clear();
    s.owner.awdlObj.events.clear();
    assert(!AirportWCL::countryDeduplicatorFor(&s).hasServedCountry("CN"));

    s.owner.awdlObj.tracker.noteEnableTransition();
    s.handleWCLAvailability(true);
    assert(!gImmediateCalls.empty());
    drainImmediate();
    assert((s.owner.awdlObj.events == std::vector<unsigned>{
        APPLE80211_M_COUNTRY_CODE_CHANGED, AirportWCL::ChannelSpecQueryCompleted}));
    assert(s.wclCountryReloadPending == 0);
    assert(gDelayedCalls.empty());
    assert(s.owner.awdlObj.tracker.notifiedCountry[0] == 'C' &&
           s.owner.awdlObj.tracker.notifiedCountry[1] == 'N');

    // 2. Explicit requestAWDLCountryResync() delivers directly even if hasServedCountry == false
    //    and wclChannelReadSerial changes before the gated task runs.
    s.owner.awdlObj.events.clear();
    s.owner.awdlObj.tracker.noteEnableTransition();
    s.requestAWDLCountryResync();
    ++s.wclChannelReadSerial;
    drainImmediate();
    assert((s.owner.awdlObj.events == std::vector<unsigned>{
        APPLE80211_M_COUNTRY_CODE_CHANGED, AirportWCL::ChannelSpecQueryCompleted}));
    assert(s.wclCountryReloadPending == 0);
    assert(gDelayedCalls.empty());

    // Subsequent IOC 449 does not double-deliver because wclCountryReloadPending == 0.
    s.owner.awdlObj.events.clear();
    AirportWCL::ChannelInfo info = {};
    assert(s.getWCL_CHANNELS_INFO(reinterpret_cast<apple80211ChannelInfo *>(&info)) == kIOReturnSuccess);
    drainImmediate();
    assert(s.owner.awdlObj.events.empty());

    // 3. World country ("ZZ") never delivers directAWDLResync or arms delayed fallback.
    memcpy(s.owner.currentCC, "ZZ", 3);
    s.owner.awdlObj.events.clear();
    s.requestAWDLCountryResync();
    drainImmediate();
    assert(s.owner.awdlObj.events.empty());
    assert(gDelayedCalls.empty());

    assert(s.refs == 1 && s.owner.refs == 1 && s.owner.wq.refs == 1 &&
           gGate.refs == 1 && s.owner.awdlObj.refs == 1);
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v2513_2_channel_complete_survives_read_serial_bump_without_double_delivery(self):
        src = (
            WCL_HARNESS_PREFIX
            + _wcl_production_defs()
            + WCL_DRAIN_HELPERS
            + r"""
int main() {
    AirportItlwmSkywalkInterface s;
    AirportWCL::countryDeduplicatorFor(&s).reset();
    s.device.ic.ic_chan_active[44] = true;
    s.device.ic.ic_channels[44].five = true;
    s.device.ic.ic_chan_active[149] = true;
    s.device.ic.ic_channels[149].five = true;
    AirportWCL::countryDeduplicatorFor(&s).noteDriverReady();
    memcpy(s.owner.currentCC, "CN", 3);
    memcpy(s.device.info.fwCC, "CN", 3);

    // Post initial country update (non-direct): sends 11 to en1 and arms 500 ms fallback.
    s.handleWCLEvent(IEEE80211_EVT_COUNTRY_CODE_UPDATE, nullptr);
    assert(gImmediateCalls.size() == 1);
    drainImmediate();
    assert((s.netIfMessages == std::vector<unsigned>{APPLE80211_M_COUNTRY_CODE_CHANGED}));
    assert(gDelayedCalls.size() == 1);
    assert(gDelayedCalls[0]->deadline == gNowMS + 500);
    assert(s.owner.awdlObj.events.empty());

    // Two consecutive IOC 449 calls bump wclChannelReadSerial from 0 -> 1 -> 2 before either
    // deferred channelComplete executes.
    AirportWCL::ChannelInfo info = {};
    assert(s.getWCL_CHANNELS_INFO(reinterpret_cast<apple80211ChannelInfo *>(&info)) == kIOReturnSuccess);
    assert(s.getWCL_CHANNELS_INFO(reinterpret_cast<apple80211ChannelInfo *>(&info)) == kIOReturnSuccess);
    assert(s.wclChannelReadSerial == 2);
    assert(gImmediateCalls.size() == 2);

    // First channelComplete (readSerial=1 != current readSerial=2) delivers [11, 224] once.
    auto *firstComplete = gImmediateCalls[0];
    auto *secondComplete = gImmediateCalls[1];
    gImmediateCalls.clear();
    firstComplete->fn(firstComplete->arg, nullptr);
    assert((s.owner.awdlObj.events == std::vector<unsigned>{
        APPLE80211_M_COUNTRY_CODE_CHANGED, AirportWCL::ChannelSpecQueryCompleted}));
    assert(s.wclCountryReloadPending == 0);

    // Second channelComplete and delayed 500 ms fallback are both clean no-ops (no duplicates).
    secondComplete->fn(secondComplete->arg, nullptr);
    drainDelayed();
    assert((s.owner.awdlObj.events == std::vector<unsigned>{
        APPLE80211_M_COUNTRY_CODE_CHANGED, AirportWCL::ChannelSpecQueryCompleted}));
    assert(s.refs == 1 && s.owner.refs == 1 && s.owner.wq.refs == 1 &&
           gGate.refs == 1 && s.owner.awdlObj.refs == 1);
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v2513_3_delayed_500ms_fallback_delivers_when_wcl_skips_ioc449_and_cancels_on_stop(self):
        src = (
            WCL_HARNESS_PREFIX
            + _wcl_production_defs()
            + WCL_DRAIN_HELPERS
            + r"""
int main() {
    AirportItlwmSkywalkInterface s;
    AirportWCL::countryDeduplicatorFor(&s).reset();
    AirportWCL::countryDeduplicatorFor(&s).noteDriverReady();
    s.owner.awdlObj.tracker.noteEnableTransition();
    memcpy(s.owner.currentCC, "CN", 3);
    memcpy(s.device.info.fwCC, "CN", 3);

    // 1. WCL skips IOC 449 after COUNTRY_CODE_UPDATE: 500 ms fallback delivers [11, 224] to AWDL.
    s.handleWCLEvent(IEEE80211_EVT_COUNTRY_CODE_UPDATE, nullptr);
    drainImmediate();
    assert((s.netIfMessages == std::vector<unsigned>{APPLE80211_M_COUNTRY_CODE_CHANGED}));
    assert(s.owner.awdlObj.events.empty());
    assert(gDelayedCalls.size() == 1);
    assert(gDelayedCalls[0]->deadline == gNowMS + 500);

    drainDelayed();
    assert((s.owner.awdlObj.events == std::vector<unsigned>{
        APPLE80211_M_COUNTRY_CODE_CHANGED, AirportWCL::ChannelSpecQueryCompleted}));
    assert(s.wclCountryReloadPending == 0);
    assert(s.owner.awdlObj.tracker.notifiedCountry[0] == 'C' &&
           s.owner.awdlObj.tracker.notifiedCountry[1] == 'N');

    // 2. Generation bump (driver reset) before 500 ms deadline invalidates pending fallback cleanly.
    memcpy(s.owner.currentCC, "US", 3);
    memcpy(s.device.info.fwCC, "US", 3);
    s.owner.awdlObj.events.clear();
    s.handleWCLEvent(IEEE80211_EVT_COUNTRY_CODE_UPDATE, nullptr);
    drainImmediate();
    assert(gDelayedCalls.size() == 1);
    s.handleWCLEvent(IEEE80211_EVT_DRIVER_RESET_BEGIN, nullptr);
    drainDelayed();
    assert(s.owner.awdlObj.events.empty());

    // 3. wclStopping before 500 ms deadline delivers nothing and releases all refs cleanly.
    AirportWCL::countryDeduplicatorFor(&s).noteDriverReady();
    memcpy(s.owner.currentCC, "JP", 3);
    memcpy(s.device.info.fwCC, "JP", 3);
    s.handleWCLEvent(IEEE80211_EVT_COUNTRY_CODE_UPDATE, nullptr);
    drainImmediate();
    assert(gDelayedCalls.size() == 1);
    s.wclStopping = true;
    drainDelayed();
    assert(s.owner.awdlObj.events.empty());

    assert(s.refs == 1 && s.owner.refs == 1 && s.owner.wq.refs == 1 &&
           gGate.refs == 1 && s.owner.awdlObj.refs == 1);
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v2513_4_bounded_5s_cooldown_retry_on_44_only_schedule_and_reset_on_149(self):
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
#include "AirportItlwm/WCL/WCL.hpp"

#define AIRPORT_TEST_AWDL_COUNTRY_SYNC 1
#define OSDynamicCast(type, ptr) static_cast<type *>(ptr)

using IOReturn = int;
enum { kIOReturnSuccess = 0 };
struct OSObject {};
struct apple80211_country_code_data { unsigned version; char cc[3]; };

struct AirportItlwmSkywalkInterface : OSObject {
    unsigned resyncRequests = 0;
    void requestAWDLCountryResync() { ++resyncRequests; }
};

struct AirportItlwm : OSObject {
    AirportItlwmSkywalkInterface netIfObj;
    AirportItlwmSkywalkInterface *fNetIf = &netIfObj;
    char currentCC[3] = "CN";
    IOReturn getCOUNTRY_CODE(OSObject *, apple80211_country_code_data *out) {
        memcpy(out->cc, currentCC, 3);
        return kIOReturnSuccess;
    }
};

struct MockRadio {
    bool ch149Allowed = true;
    bool awdlChannelAllowed(uint8_t ch) const {
        if (ch == 149) return ch149Allowed;
        return ch == 6 || ch == 44;
    }
};

struct MockSync {
    uint8_t channels[16] = {};
};

class AirportItlwmAWDLInterface {
public:
    AirportItlwm owner;
    MockRadio radioObj;
    MockRadio *radio = &radioObj;
    MockSync sync = {};
    AirportWCL::AWDLCountrySyncTracker countrySync = {};
    bool requested = true;
    bool running = true;
    bool stopping = false;
    bool sequenceConfigured = true;
    uint64_t mockNowUS = 10000000ULL;

    bool isAWDLCountrySyncReady() const { return requested && running && !stopping; }
    OSObject *getController() { return &owner; }
    void noteAWDLCountryNotified(const char *cc);
    void noteAWDLDriverReset();
    void maybeResyncAWDLCountry(bool worldFallbackSchedule);

private:
    friend struct AirportWCL::Detail::AWDLAccess;
    uint64_t countrySyncNowUS() const { return mockNowUS; }
};

"""
            + awdl_defs
            + r"""

int main() {
    AirportItlwmAWDLInterface awdl;
    awdl.countrySync.reset();
    awdl.countrySync.noteEnableTransition();

    const uint8_t ch44Only[16] = {6, 44, 44, 44, 0, 44, 44, 44, 6, 44, 44, 44, 0, 44, 44, 44};
    const uint8_t ch149Plan[16] = {6, 149, 149, 149, 0, 149, 149, 149, 6, 149, 149, 149, 0, 149, 149, 149};
    memcpy(awdl.sync.channels, ch44Only, 16);

    // 1. World code ("ZZ") or disallowed Ch 149 never triggers fallback resync.
    memcpy(awdl.owner.currentCC, "ZZ", 3);
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 0);

    memcpy(awdl.owner.currentCC, "CN", 3);
    awdl.radioObj.ch149Allowed = false;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 0);
    awdl.radioObj.ch149Allowed = true;

    // 2. Bounded 5 s cooldown retry up to 5 attempts per enableEpoch.
    awdl.mockNowUS = 10000000ULL;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 1);

    // Within 5 s cooldown: suppressed even if country notification was recorded.
    awdl.noteAWDLCountryNotified("CN");
    awdl.mockNowUS = 11000000ULL;
    awdl.maybeResyncAWDLCountry(true);
    awdl.mockNowUS = 14999999ULL;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 1);

    // At +5 s boundaries: attempts #2, #3, #4, #5 fire cleanly.
    for (unsigned attempt = 2; attempt <= 5; ++attempt) {
        awdl.mockNowUS = 10000000ULL + (attempt - 1) * 5000000ULL;
        awdl.maybeResyncAWDLCountry(true);
        assert(awdl.owner.netIfObj.resyncRequests == attempt);
    }

    // Attempt #6 is blocked after FallbackResyncMaxAttempts (5).
    awdl.mockNowUS = 40000000ULL;
    awdl.maybeResyncAWDLCountry(true);
    awdl.mockNowUS = 90000000ULL;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 5);
    assert(awdl.countrySync.fallbackResyncAttempts == 5);

    // 3. Adopting a schedule containing Ch 149 resets retry budget & cooldown cleanly.
    memcpy(awdl.sync.channels, ch149Plan, 16);
    awdl.mockNowUS = 91000000ULL;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 5);
    assert(awdl.countrySync.fallbackResyncAttempts == 0);
    assert(awdl.countrySync.fallbackResyncLastUS == 0);
    assert(awdl.countrySync.notifiedCountry[0] == 'C' &&
           awdl.countrySync.notifiedCountry[1] == 'N');

    // A later 44-only regression gets a fresh retry budget immediately.
    memcpy(awdl.sync.channels, ch44Only, 16);
    awdl.mockNowUS = 92000000ULL;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 6);
    assert(awdl.countrySync.fallbackResyncAttempts == 1);

    // 4. Enable transition & driver reset both reset retry state cleanly.
    awdl.countrySync.noteEnableTransition();
    assert(awdl.countrySync.fallbackResyncAttempts == 0);
    assert(awdl.countrySync.fallbackResyncLastUS == 0);
    awdl.mockNowUS = 93000000ULL;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 7);

    awdl.noteAWDLDriverReset();
    assert(awdl.countrySync.fallbackResyncAttempts == 0);
    assert(awdl.countrySync.fallbackResyncLastUS == 0);
    awdl.mockNowUS = 93500000ULL;
    awdl.maybeResyncAWDLCountry(true);
    assert(awdl.owner.netIfObj.resyncRequests == 8);

    return 0;
}
"""
        )
        self.compile_run(src)


if __name__ == "__main__":
    unittest.main()
