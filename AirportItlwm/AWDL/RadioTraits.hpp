// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef AIRPORT_AWDL_RADIO_TRAITS_HPP
#define AIRPORT_AWDL_RADIO_TRAITS_HPP

#include <stddef.h>
#include <stdint.h>

namespace AirportAWDL {
namespace Detail {
template <typename R>
inline auto clearRealtime(R &r, int) -> decltype(r.clearRealtimeState(), void()) {
    r.clearRealtimeState();
}
template <typename R>
inline void clearRealtime(R &, long) {}

template <typename R>
inline auto updateRealtime(R &r, const void *raw, size_t cap, int)
    -> decltype(r.updateRealtimeRegistration(raw, cap)) {
    return r.updateRealtimeRegistration(raw, cap);
}
template <typename R>
inline bool updateRealtime(R &, const void *, size_t, long) { return false; }

template <typename R>
inline auto setLLWPeer(R &r, const uint8_t *peer, bool active, int)
    -> decltype(r.setLLWRealtimePeer(peer, active), void()) {
    r.setLLWRealtimePeer(peer, active);
}
template <typename R>
inline void setLLWPeer(R &, const uint8_t *, bool, long) {}

template <typename R>
inline auto hasRealtimePeer(const R &r, const uint8_t *addr, int)
    -> decltype(r.hasRealtimePeer(addr)) {
    return r.hasRealtimePeer(addr);
}
template <typename R>
inline bool hasRealtimePeer(const R &, const uint8_t *, long) { return false; }

template <typename R>
inline auto realtimeMask(const R &r, int) -> decltype(r.realtimeSessionMask) {
    return r.realtimeSessionMask;
}
template <typename R>
inline uint32_t realtimeMask(const R &, long) { return 0U; }

template <typename R>
inline auto idleUnboundFlag(const R &r, int) -> decltype(r.idleUnbound) {
    return r.idleUnbound;
}
template <typename R>
inline bool idleUnboundFlag(const R &, long) { return false; }

template <typename R>
inline auto idleUnbindsCount(const R &r, int) -> decltype(r.idleUnbinds) {
    return r.idleUnbinds;
}
template <typename R>
inline uint64_t idleUnbindsCount(const R &, long) { return 0ULL; }

template <typename R>
inline auto idleRebindsCount(const R &r, int) -> decltype(r.idleRebinds) {
    return r.idleRebinds;
}
template <typename R>
inline uint64_t idleRebindsCount(const R &, long) { return 0ULL; }

template <typename R>
inline auto idleBlockMaskValue(const R &r, int) -> decltype(r.idleBlockMask) {
    return r.idleBlockMask;
}
template <typename R>
inline uint32_t idleBlockMaskValue(const R &, long) { return 0U; }

template <typename R>
inline auto lightUnicastCooldown(const R &r, uint64_t nowUS, int)
    -> decltype(r.lightUnicastCooldownUS(nowUS)) {
    return r.lightUnicastCooldownUS(nowUS);
}
template <typename R>
inline uint64_t lightUnicastCooldown(const R &, uint64_t, long) { return 5000000ULL; }

template <typename R, typename P>
inline auto evalIdleUnbindExt(R &r, uint64_t nowUS, uint16_t winChan, bool baseIdle,
                              P &policy, uint16_t &svcChan, uint32_t blockMask,
                              bool transientBcast, int)
    -> decltype(r.evaluateIdleUnbind(nowUS, winChan, baseIdle, policy, svcChan,
                                     blockMask, transientBcast)) {
    return r.evaluateIdleUnbind(nowUS, winChan, baseIdle, policy, svcChan,
                                blockMask, transientBcast);
}
template <typename R, typename P>
inline auto evalIdleUnbindExt(R &r, uint64_t nowUS, uint16_t winChan, bool baseIdle,
                              P &policy, uint16_t &svcChan, uint32_t, bool, long)
    -> decltype(r.evaluateIdleUnbind(nowUS, winChan, baseIdle, policy, svcChan)) {
    return r.evaluateIdleUnbind(nowUS, winChan, baseIdle, policy, svcChan);
}
template <typename R, typename P>
inline bool evalIdleUnbindExt(R &, uint64_t, uint16_t, bool, P &, uint16_t &,
                              uint32_t, bool, ...) {
    return false;
}

template <typename R>
inline auto setTxFlushed(R &r, void (*fn)(void *, uint64_t), int)
    -> decltype(r.awdlTxFlushed = fn, void()) {
    r.awdlTxFlushed = fn;
}
template <typename R>
inline void setTxFlushed(R &, void (*)(void *, uint64_t), long) {}

template <typename R>
inline auto notifyTxFlushed(const R &r, void *receiver, uint64_t token, int)
    -> decltype(r.awdlTxFlushed ? (r.awdlTxFlushed(receiver, token), true) : false) {
    if (!r.awdlTxFlushed) return false;
    r.awdlTxFlushed(receiver, token);
    return true;
}
template <typename R>
inline auto realtimeOrHeavyMedia(const R &r, uint64_t nowUS, int)
    -> decltype(r.llwRealtime || r.realtimeSessionMask != 0 ||
                r.heavyTransmitActive(nowUS) || r.heavyReceiveActive(nowUS)) {
    return r.llwRealtime || r.realtimeSessionMask != 0 ||
        r.heavyTransmitActive(nowUS) || r.heavyReceiveActive(nowUS);
}
template <typename R>
inline bool realtimeOrHeavyMedia(const R &r, uint64_t, long) {
    return realtimeMask(r, 0) != 0;
}

template <typename R>
inline bool notifyTxFlushed(const R &, void *, uint64_t, long) {
    return false;
}
template <typename R>
inline auto pureRXSmallAckBypass(const R &radio, uint64_t nowUS, size_t pktLen, size_t heavyBytes, int)
    -> decltype((void)radio.awdlRadio.lastHeavyRXPayloadUS,
                (void)radio.awdlRadio.heavyTransmitActive(nowUS),
                (void)radio.com.txq[radio.awdlRadio.blockAckTX.queue].queued,
                bool()) {
    const auto &state = radio.awdlRadio;
    const auto &txBA = state.blockAckTX;
    const bool recentHeavyRX = state.lastHeavyRXPayloadUS &&
        nowUS >= state.lastHeavyRXPayloadUS &&
        nowUS - state.lastHeavyRXPayloadUS < 5000000ULL;
    return pktLen < heavyBytes && !state.heavyTransmitActive(nowUS) && recentHeavyRX &&
        (!txBA.configured || !radio.com.txq[txBA.queue].queued);
}
template <typename R>
inline bool pureRXSmallAckBypass(const R &, uint64_t, size_t, size_t, long) {
    return false;
}
struct InterfaceAccess {
    template <typename I>
    static inline auto resetFastPathState(I &iface, int)
        -> decltype((void)iface.nativePeerNotifyCache[0].lastUS,
                    (void)iface.heavyTxBurstPeer[0],
                    (void)iface.heavyTxBurstStartUS,
                    (void)iface.heavyTxBurstCount,
                    void()) {
        for (unsigned i = 0; i < 8U; ++i) {
            for (unsigned b = 0; b < 6U; ++b)
                iface.nativePeerNotifyCache[i].address[b] = 0;
            iface.nativePeerNotifyCache[i].lastUS = 0;
        }
        for (unsigned b = 0; b < 6U; ++b)
            iface.heavyTxBurstPeer[b] = 0;
        iface.heavyTxBurstStartUS = 0;
        iface.heavyTxBurstCount = 0;
    }
    template <typename I>
    static inline void resetFastPathState(I &, long) {}
    template <typename I, typename R>
    static inline auto latchHeavyTxDuringRX(I &iface, const R &radio, const uint8_t *peer,
                                            uint64_t nowUS, int)
        -> decltype((void)iface.heavyTxBurstPeer,
                    (void)iface.heavyTxBurstStartUS,
                    (void)iface.heavyTxBurstCount,
                    (void)radio.awdlRadio.heavyReceiveActive(nowUS),
                    (void)radio.awdlRadio.heavyTransmitActive(nowUS),
                    bool()) {
        const auto &state = radio.awdlRadio;
        if (!state.heavyReceiveActive(nowUS) || state.heavyTransmitActive(nowUS)) {
            iface.heavyTxBurstCount = 0;
            iface.heavyTxBurstStartUS = 0;
            return true;
        }
        bool samePeer = true;
        for (unsigned i = 0; i < 6; ++i) {
            if (iface.heavyTxBurstPeer[i] != peer[i]) {
                samePeer = false;
                break;
            }
        }
        if (!samePeer || !iface.heavyTxBurstStartUS || nowUS < iface.heavyTxBurstStartUS ||
            nowUS - iface.heavyTxBurstStartUS > 250000ULL) {
            for (unsigned i = 0; i < 6; ++i) iface.heavyTxBurstPeer[i] = peer[i];
            iface.heavyTxBurstStartUS = nowUS;
            iface.heavyTxBurstCount = 1U;
        } else if (iface.heavyTxBurstCount < 4U) {
            ++iface.heavyTxBurstCount;
        }
        return iface.heavyTxBurstCount >= 4U;
    }
    template <typename I, typename R>
    static inline bool latchHeavyTxDuringRX(I &, const R &, const uint8_t *, uint64_t, long) {
        return true;
    }
    template <typename I, typename F>
    static inline auto receiveNotifyNativePeer(I &iface, const F &frame, int)
        -> decltype((void)iface.nativePeerNotifyCache[0].lastUS,
                    (void)iface.nativePeerNotifyNowUS(),
                    void()) {
        const uint64_t nowUS = iface.nativePeerNotifyNowUS();
        unsigned emptySlot = 8U, oldestSlot = 0U;
        uint64_t oldestUS = UINT64_MAX;
        for (unsigned i = 0; i < 8U; ++i) {
            const auto &slot = iface.nativePeerNotifyCache[i];
            if (slot.lastUS) {
                bool match = true;
                for (unsigned b = 0; b < 6; ++b) {
                    if (slot.address[b] != frame.source[b]) {
                        match = false;
                        break;
                    }
                }
                if (match) {
                    if (nowUS >= slot.lastUS && nowUS - slot.lastUS < 50000ULL)
                        return;
                    const uint64_t before = iface.nativeDataPeerNotifications;
                    iface.notifyNativeDataPeer(frame);
                    if (iface.nativeDataPeerNotifications != before)
                        iface.nativePeerNotifyCache[i].lastUS = nowUS ? nowUS : 1ULL;
                    return;
                }
                if (slot.lastUS < oldestUS) {
                    oldestUS = slot.lastUS;
                    oldestSlot = i;
                }
            } else if (emptySlot == 8U) {
                emptySlot = i;
            }
        }
        const uint64_t before = iface.nativeDataPeerNotifications;
        iface.notifyNativeDataPeer(frame);
        if (iface.nativeDataPeerNotifications != before) {
            const unsigned target = emptySlot < 8U ? emptySlot : oldestSlot;
            for (unsigned b = 0; b < 6; ++b)
                iface.nativePeerNotifyCache[target].address[b] = frame.source[b];
            iface.nativePeerNotifyCache[target].lastUS = nowUS ? nowUS : 1ULL;
        }
    }
    template <typename I, typename F>
    static inline void receiveNotifyNativePeer(I &iface, const F &frame, long) {
        iface.notifyNativeDataPeer(frame);
    }
};
}

template <typename R>
inline void clearRealtimeSessionsOn(R &r) { Detail::clearRealtime(r, 0); }
template <typename R>
inline bool updateRealtimeRegistrationOn(R &r, const void *raw, size_t cap) {
    return Detail::updateRealtime(r, raw, cap, 0);
}
template <typename R>
inline void setLLWRealtimePeerOn(R &r, const uint8_t *peer, bool active) {
    Detail::setLLWPeer(r, peer, active, 0);
}
template <typename R>
inline bool hasRealtimePeerOn(const R &r, const uint8_t *addr) {
    return Detail::hasRealtimePeer(r, addr, 0);
}
template <typename R>
inline uint32_t realtimeSessionMaskOf(const R &r) { return Detail::realtimeMask(r, 0); }
template <typename R>
inline bool idleUnboundOf(const R &r) { return Detail::idleUnboundFlag(r, 0); }
template <typename R>
inline uint64_t idleUnbindsOf(const R &r) { return Detail::idleUnbindsCount(r, 0); }
template <typename R>
inline uint64_t idleRebindsOf(const R &r) { return Detail::idleRebindsCount(r, 0); }
template <typename R>
inline uint32_t idleBlockMaskOf(const R &r) { return Detail::idleBlockMaskValue(r, 0); }
template <typename R>
inline uint64_t lightUnicastCooldownOf(const R &r, uint64_t nowUS) {
    return Detail::lightUnicastCooldown(r, nowUS, 0);
}
template <typename R, typename P>
inline bool evaluateIdleUnbindOn(R &r, uint64_t nowUS, uint16_t winChan, bool baseIdle,
                                 P &policy, uint16_t &svcChan, uint32_t blockMask = 0U,
                                 bool transientBcast = false) {
    return Detail::evalIdleUnbindExt(r, nowUS, winChan, baseIdle, policy, svcChan,
                                     blockMask, transientBcast, 0);
}
template <typename R>
inline void setTxFlushedCallbackOn(R &r, void (*fn)(void *, uint64_t)) {
    Detail::setTxFlushed(r, fn, 0);
}
template <typename R>
inline bool notifyTxFlushedOn(const R &r, void *receiver, uint64_t token) {
    return Detail::notifyTxFlushed(r, receiver, token, 0);
}
template <typename R>
inline bool realtimeOrHeavyMediaActiveOf(const R &r, uint64_t nowUS) {
    return Detail::realtimeOrHeavyMedia(r, nowUS, 0);
}
template <typename R>
inline bool pureRXSmallAckBypassOn(const R &radio, uint64_t nowUS, size_t pktLen, size_t heavyBytes) {
    return Detail::pureRXSmallAckBypass(radio, nowUS, pktLen, heavyBytes, 0);
}
template <typename I>
inline void resetInterfaceFastPathStateOn(I &iface) {
    Detail::InterfaceAccess::resetFastPathState(iface, 0);
}
template <typename I, typename R>
inline bool shouldLatchHeavyTxDuringRXOn(I &iface, const R &radio, const uint8_t *peer, uint64_t nowUS) {
    return Detail::InterfaceAccess::latchHeavyTxDuringRX(iface, radio, peer, nowUS, 0);
}
template <typename I, typename F>
inline void receiveNotifyNativePeerOn(I &iface, const F &frame) {
    Detail::InterfaceAccess::receiveNotifyNativePeer(iface, frame, 0);
}
}

#endif
