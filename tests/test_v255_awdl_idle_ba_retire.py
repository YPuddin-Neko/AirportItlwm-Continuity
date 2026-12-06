# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit and integration tests for v2.5.5 AWDL idle BlockAck retirement and unbind guards:

1. Fix 1A (RX BlockAck idle retirement):
   - Active RX BA sessions refresh lastDataUS on valid RX MPDUs & BAR frames.
   - Idle RX BA sessions expire cleanly via requestAWDLBlockAckEnd (DELBA + TID/station removal)
     after 5.0s when infraRealtimeActive (10.0s otherwise), while peers remain observed via PSF.
   - Active AirDrop/Sidecar/FaceTime/LLW, nativeCached peers, and non-empty reorder buffers
     never retire prematurely.
2. Fix 1B (TX BlockAckQueue idle retirement):
   - Idle TXBlockAckQueue in Agreed or Asking phases retires back to Idle via releasePeer
     after 5.0s when infraRealtimeActive (10.0s otherwise) without incrementing handovers.
   - Active TX, queued frames, in-flight management tokens, realtime peers, and nativeCached
     peers never retire prematurely.
3. Fix 2A (Stray unicast cooldown, 1-shot immediateBroadcast, RadioIdleBlockMask):
   - During infraRealtimeActive without recent heavy (>= 512 B) frames, non-heavy stray unicast
     cooldown shortens from 5.0s -> 2.0s; heavy frames and !infraRealtimeActive retain full 5.0s.
   - 1-shot immediateBroadcast rebinds for the MIF transmission without resetting
     idleEligibleSinceUS, preventing repeated 1.5s-3.0s grace locks.
   - RadioIdleBlockMask reports exact active blocker bits and < 1,025 ms watchdog holds.
4. Freestanding x86_64 kext ABI check:
   - Zero __cxa_guard_acquire / __cxa_guard_release / __cxa_atexit symbols in RadioState.hpp,
     RadioTraits.hpp, BlockAck.hpp, and TXBlockAck.hpp under -mkernel -fapple-kext.
"""
import pathlib
import subprocess
import tempfile
import unittest

import test_awdl_preview91 as p91
import test_awdl_preview112 as p112
import test_regressions as support

ROOT = pathlib.Path(__file__).resolve().parents[1]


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


class V255AwdlIdleBARetireTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v255_fix1a_rx_blockack_idle_retirement(self):
        extra = r"""
static std::unique_ptr<Packet> makeBAR(const uint8_t ra[6], const uint8_t ta[6], uint8_t tid, uint16_t ssn) {
    auto m = std::unique_ptr<Packet>(new Packet);
    m->bytes.assign(20, 0);
    uint8_t *p = m->bytes.data();
    p[0] = 0x84;
    p[1] = 0x00;
    copyAddress(p + 4, ra);
    copyAddress(p + 10, ta);
    putLE16(p + 16, uint16_t(0x0004U | (uint16_t(tid & 0x0f) << 12)));
    putLE16(p + 18, uint16_t((ssn & 0x0fff) << 4));
    return m;
}

int main() {
    // 1. infraRealtimeActive == true: idle RX BA retires after 5.0s even while peer beacons PSF;
    //    valid RX MPDUs and matching BAR frames both refresh session.lastDataUS!
    {
        nowUS = 10000000ULL;
        ItlIwx d;
        d.awdlRadio.listener = true;
        d.awdlRadio.binding = true;
        d.awdlRadio.infraRealtimeActive = true;
        auto r = request(d, 0, 0, 100);
        unsigned b = start(d, r);
        assert(d.awdlHasRXBA());
        assert(d.awdlBA.peers[0].sessions[0].lastDataUS == nowUS);

        // At +4.9s (peer still observed via PSF): must NOT retire yet!
        nowUS += 4900000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());

        // Valid RX MPDU refreshes lastDataUS!
        auto p0 = packet(d, r, 100, 1);
        receive(d, p0.get(), b, 100, 101);
        assert(d.awdlBA.peers[0].sessions[0].lastDataUS == nowUS);
        nowUS += 4500000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());

        // Matching BAR frame refreshes lastDataUS!
        auto bar = makeBAR(d.awdlRadio.address, r.peer, 0, 101);
        iwx_rx_mpdu_desc desc = {};
        desc.status = IWX_RX_MPDU_RES_STATUS_SRC_STA_FOUND | (d.com.sc_rxba_data[b].sta_id << 24);
        desc.reorder_data = (b << 24) | 101;
        mbuf_list ml;
        assert(d.receiveAWDLReordered(bar.get(), &desc, &ml));
        assert(d.awdlBA.peers[0].sessions[0].lastDataUS == nowUS);
        nowUS += 4900000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());

        // At +5.05s since BAR (still observed via PSF!): queues DELBA & tears down cleanly!
        nowUS += 150000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(d.ends.size() == 1 && d.ends[0].teardown);
        uint64_t cookie = 0;
        assert(!d.prepareAWDLBlockAck(d.ends[0], cookie));
        d.completeAWDLBlockAckEnd(d.ends[0], cookie);
        d.serviceAWDLBlockAck();
        assert(!d.awdlHasRXBA() && d.com.sc_rx_ba_sessions == 0 && !d.awdlBA.peers[0].station);
    }

    // 2. Ordinary idle (!infraRealtimeActive): uses 10.0s threshold!
    {
        nowUS = 30000000ULL;
        ItlIwx d;
        d.awdlRadio.listener = true;
        d.awdlRadio.binding = true;
        d.awdlRadio.infraRealtimeActive = false;
        auto r = request(d, 0, 0, 10);
        start(d, r);
        nowUS += 9900000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());

        nowUS += 200000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(d.ends.size() == 1 && d.ends[0].teardown);
        nowUS += 3000001ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(!d.awdlHasRXBA() && d.com.sc_rx_ba_sessions == 0 && !d.awdlBA.peers[0].station);
    }

    // 3. Protections: nativeCached, realtimeSessionMask, non-empty reorder_buf, heavyReceiveActive,
    //    and activeUnicastPeer MUST NEVER retire prematurely!
    {
        nowUS = 60000000ULL;
        ItlIwx d;
        d.awdlRadio.listener = true;
        d.awdlRadio.binding = true;
        d.awdlRadio.infraRealtimeActive = true;
        auto r = request(d, 0, 0, 200);
        unsigned b = start(d, r);

        // (a) nativeCached
        d.awdlPeers.peers[0].nativeCached = true;
        nowUS += 20000000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());
        d.awdlPeers.peers[0].nativeCached = false;

        // (b) realtimeSessionMask peer (Sidecar/FaceTime/AirPlay/LLW)
        d.awdlRadio.setLLWRealtimePeer(r.peer, true);
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());
        d.awdlRadio.setLLWRealtimePeer(r.peer, false);

        // (c) activeUnicastPeer (< 5.0s)
        d.awdlPeers.peers[0].lastUnicastDataUS = nowUS - 1000000ULL;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());
        d.awdlPeers.peers[0].lastUnicastDataUS = 0;

        // (d) heavyReceiveActive (< 300 ms)
        d.awdlRadio.lastHeavyRXPayloadUS = nowUS - 100000ULL;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());
        d.awdlRadio.lastHeavyRXPayloadUS = 0;

        // (e) non-empty reorder buffer (num_stored > 0)
        d.com.sc_rxba_data[b].reorder_buf.num_stored = 1;
        d.serviceAWDLBlockAck();
        assert(d.awdlHasRXBA() && d.ends.empty());
        d.com.sc_rxba_data[b].reorder_buf.num_stored = 0;

        // Once all protections clear, retires cleanly!
        d.serviceAWDLBlockAck();
        assert(d.ends.size() == 1 && d.ends[0].teardown);
        assert(!d.clearAWDLBlockAck());
    }
    return 0;
}
"""
        self.compile_run(p91._build_ba_harness(extra))

    def test_v255_fix1b_tx_blockack_idle_retirement(self):
        extra = r"""
static void setupTXBA(ItlIwx &d, TXBlockAckQueue::Phase phase) {
    auto r = txPeer(d);
    prepareTX(d, r);
    if (phase == TXBlockAckQueue::Agreed)
        agreeTX(d);
}

int main() {
    // 1. Agreed idle TX BA under infraRealtimeActive retires at 5.0s -> DELBA -> Idle, handovers == 0!
    {
        nowUS = 10000000ULL;
        ItlIwx d;
        d.awdlRadio.infraRealtimeActive = true;
        setupTXBA(d, TXBlockAckQueue::Agreed);
        auto &tx = d.awdlRadio.blockAckTX;

        nowUS += 4900000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Agreed);

        nowUS += 200000ULL; // 5.1s idle while peer still beacons PSF!
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Retiring && tx.releasePeer && tx.needDelba);

        // Simulate DELBA ACK -> complete teardown to Idle without inflating handovers:
        tx.managementToken = 77;
        d.completeAWDLTXManagement(77, true);
        assert(!tx.needDelba);
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Idle && !tx.configured);
        assert(!d.awdlBA.peers[0].station);
        assert(d.awdlRadio.blockAckTXStats.handovers == 0);
    }

    // 2. Asking idle TX BA under !infraRealtimeActive retires at 10.0s directly to Idle (no DELBA), handovers == 0!
    {
        nowUS = 40000000ULL;
        ItlIwx d;
        d.awdlRadio.infraRealtimeActive = false;
        setupTXBA(d, TXBlockAckQueue::Asking);
        auto &tx = d.awdlRadio.blockAckTX;

        nowUS += 9900000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Asking);

        nowUS += 200000ULL; // 10.1s idle while peer still beacons PSF!
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Idle && !tx.configured);
        assert(!d.awdlBA.peers[0].station);
        assert(d.awdlRadio.blockAckTXStats.handovers == 0);
    }

    // 3. Protections: queued TX, managementToken, nativeCached, realtimePeer, heavyTransmitActive!
    {
        nowUS = 70000000ULL;
        ItlIwx d;
        d.awdlRadio.infraRealtimeActive = true;
        setupTXBA(d, TXBlockAckQueue::Agreed);
        auto &tx = d.awdlRadio.blockAckTX;
        nowUS += 20000000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;

        // (a) queued TX frames (non-stalled recent progress still blocks idle retire)
        d.com.txq[tx.queue].queued = 1;
        tx.paused = true;
        tx.lastProgressUS = nowUS;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Agreed);
        d.com.txq[tx.queue].queued = 0;

        // (b) in-flight management token
        tx.managementToken = 99;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Agreed);
        tx.managementToken = 0;

        // (c) nativeCached peer
        d.awdlPeers.peers[0].nativeCached = true;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Agreed);
        d.awdlPeers.peers[0].nativeCached = false;

        // (d) realtimeSessionMask peer
        d.awdlRadio.setLLWRealtimePeer(tx.peer, true);
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Agreed);
        d.awdlRadio.setLLWRealtimePeer(tx.peer, false);

        // (e) heavyTransmitActive (< 500 ms)
        tx.lastHeavyDataUS = nowUS - 100000ULL;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Agreed);
        tx.lastHeavyDataUS = 0;

        // Once clear, retires cleanly:
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Retiring && tx.releasePeer);
        nowUS += 1000001ULL;
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Idle && !tx.configured);
        assert(d.awdlRadio.blockAckTXStats.handovers == 0);
    }

    // 4. Genuine peer handover STILL increments blockAckTXStats.handovers!
    {
        nowUS = 100000000ULL;
        ItlIwx d;
        setupTXBA(d, TXBlockAckQueue::Agreed);
        auto r1 = request(d, 1, 0, 50);
        d.awdlPeers.peers[1].metadata.fields |= HTCapabilities;
        d.awdlPeers.peers[1].metadata.rxHTMcs = 0xff;
        d.awdlPeers.peers[1].htCapabilitiesReceivedUS = nowUS;
        nowUS += 2000000ULL;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.awdlPeers.peers[1].lastSeenUS = nowUS;
        d.awdlRadio.blockAckTX.demand(r1.peer, TXBlockAckQueue::HeavyFrameBytes, nowUS, true, true);
        assert(d.awdlRadio.blockAckTX.phase == TXBlockAckQueue::Retiring &&
               d.awdlRadio.blockAckTX.releasePeer);
        d.awdlRadio.blockAckTX.needDelba = false;
        d.serviceAWDLTXBlockAck();
        assert(d.awdlRadio.blockAckTXStats.handovers == 1);
        assert(d.awdlRadio.blockAckTX.phase == TXBlockAckQueue::Requested);
        assert(sameAddress(d.awdlRadio.blockAckTX.peer, r1.peer));
    }
    return 0;
}
"""
        self.compile_run(p91._build_ba_harness(extra))

    def test_v255_fix2a_stray_unicast_cooldown_immediate_bcast_and_block_mask(self):
        tick_src = _awdl_tick_harness(
            r"""
int main() {
    // Part A: RadioState::evaluateIdleUnbind light cooldown (2s vs 5s) + all RadioIdleBlockMask bits
    {
        RadioState st = {};
        RadioState::GrantPolicy pol = {};
        uint16_t svc = 149;
        uint64_t t = 50000000ULL;
        st.infraAssociated = true;
        st.infraRealtimeActive = false;

        // 0. Ordinary associated Wi-Fi (!infraRealtimeActive) MUST block idle unbind with IdleBlockInfraNormal:
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t, 149, true, pol, svc));
        assert((st.idleBlockMask & RadioState::IdleBlockInfraNormal) != 0);
        assert(st.idleEligibleSinceUS == 0);

        // Enable infraRealtimeActive for AirPlay 2 idle-unbind mask tests:
        st.infraRealtimeActive = true;

        // 1. External mask bits propagate accurately:
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t, 149, false, pol, svc, RadioState::IdleBlockRXBA, false));
        assert(st.idleBlockMask == RadioState::IdleBlockRXBA);

        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t, 149, false, pol, svc, RadioState::IdleBlockActivePeer, false));
        assert(st.idleBlockMask == RadioState::IdleBlockActivePeer);

        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t, 149, false, pol, svc, RadioState::IdleBlockUnicastOrBA, false));
        assert(st.idleBlockMask == RadioState::IdleBlockUnicastOrBA);

        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t, 149, false, pol, svc, RadioState::IdleBlockTxQueue, false));
        assert(st.idleBlockMask == RadioState::IdleBlockTxQueue);

        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t, 149, false, pol, svc, RadioState::IdleBlockLLW, false));
        assert(st.idleBlockMask == RadioState::IdleBlockLLW);

        // 2. Internal mask bits: realtimeSessionMask (including "airdrop" slot 4!), TXBA, HeavyData, RXPayloadCooldown:
        {
            uint8_t reg[0xac] = {};
            const uint8_t adPeer[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
            memcpy(reg + 4, adPeer, 6);
            reg[0x0c] = 7; // strlen("airdrop")
            memcpy(reg + 0x10, "airdrop", 7);
            reg[0xa8] = 1; // active
            assert(st.updateRealtimeRegistration(reg, sizeof(reg)));
            assert((st.realtimeSessionMask & (1U << 4U)) != 0);
            assert(st.hasRealtimePeer(adPeer));
            svc = 149; pol = {};
            assert(!st.evaluateIdleUnbind(t, 149, true, pol, svc));
            assert((st.idleBlockMask & RadioState::IdleBlockRealtimeSession) != 0);
            reg[0xa8] = 0; // inactive
            assert(st.updateRealtimeRegistration(reg, sizeof(reg)));
            assert(st.realtimeSessionMask == 0U && !st.hasRealtimePeer(adPeer));
        }

        st.blockAckTX.phase = TXBlockAckQueue::Agreed;
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t, 149, true, pol, svc));
        assert((st.idleBlockMask & RadioState::IdleBlockTXBA) != 0);
        st.blockAckTX.phase = TXBlockAckQueue::Idle;

        // 3. Light stray RX packet while disassociated (!infraAssociated && !infraRealtimeActive) keeps full 5.0s cooldown:
        st.infraAssociated = false;
        st.infraRealtimeActive = false;
        st.lastRXPayloadUS = t;
        st.lastHeavyRXPayloadUS = 0;
        assert(st.lightUnicastCooldownUS(t + 1000000ULL) == 5000000ULL);
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t + 3500000ULL, 149, true, pol, svc));
        assert((st.idleBlockMask & RadioState::IdleBlockRXPayloadCooldown) != 0);
        assert(st.idleEligibleSinceUS == 0);
        // After 5.0s, enters grace (IdleBlockGrace):
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t + 5000000ULL, 149, true, pol, svc));
        assert(st.idleBlockMask == RadioState::IdleBlockGrace && st.idleEligibleSinceUS == t + 5000000ULL);

        // 4. Light stray RX packet while infraRealtimeActive uses shortened 2.0s cooldown:
        st.infraAssociated = true;
        st.infraRealtimeActive = true;
        st.idleEligibleSinceUS = 0;
        st.lastRXPayloadUS = t;
        st.lastHeavyRXPayloadUS = 0;
        st.blockAckTX.lastHeavyDataUS = 0;
        assert(st.lightUnicastCooldownUS(t + 1000000ULL) == 2000000ULL);
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t + 1800000ULL, 149, true, pol, svc));
        assert((st.idleBlockMask & RadioState::IdleBlockRXPayloadCooldown) != 0);
        assert(st.idleEligibleSinceUS == 0);
        // At +2.0s, cooldown clears and 1.5s grace starts:
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t + 2000000ULL, 149, true, pol, svc));
        assert(st.idleBlockMask == RadioState::IdleBlockGrace && st.idleEligibleSinceUS == t + 2000000ULL);

        // 5. Heavy (>= 512 B) RX or TX frame keeps full 5.0s cooldown even during infraRealtimeActive:
        st.idleEligibleSinceUS = 0;
        st.lastRXPayloadUS = t;
        st.lastHeavyRXPayloadUS = t;
        assert(st.lightUnicastCooldownUS(t + 2500000ULL) == 5000000ULL);
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t + 2500000ULL, 149, true, pol, svc));
        assert((st.idleBlockMask & RadioState::IdleBlockRXPayloadCooldown) != 0);
        // At +5.0s, heavy cooldown expires:
        svc = 149; pol = {};
        assert(!st.evaluateIdleUnbind(t + 5000000ULL, 149, true, pol, svc));
        assert(st.idleBlockMask == RadioState::IdleBlockGrace);

        st.lastHeavyRXPayloadUS = 0;
        st.blockAckTX.lastHeavyDataUS = t;
        assert(st.lightUnicastCooldownUS(t + 2500000ULL) == 5000000ULL);
        assert(st.lightUnicastCooldownUS(t + 5000000ULL) == 2000000ULL);
    }

    // Part B: Full AirportItlwmAWDLInterface::tick() test of:
    //   1. peer.lastUnicastDataUS using 2.0s light cooldown under infraRealtimeActive
    //   2. immediateBroadcast (AirDrop discovery) resetting idleEligibleSinceUS so Binding 1 holds
    //      a full 1.5s bound listen window for peer replies even during infraRealtimeActive, then
    //      cleanly returning to >= 90% unbind with < 700 ms max AW gap once quiet!
    {
        clockUS = 20000000ULL;
        AirportItlwmAWDLInterface i;
        i.device.awdlRadio.listener = true;
        i.device.awdlRadio.binding = true;
        i.device.com.ns_nstate = IEEE80211_S_RUN;
        i.device.awdlRadio.infraChannel = 48;
        i.device.awdlRadio.infraRealtimeActive = true;
        i.device.awdlRadio.infraRealtimeHoldUntilUS = clockUS + 60000000ULL;

        const uint16_t infraPrio[16] = {48, 48, 149, 0, 0, 0, 0, 48, 6, 48, 149, 48, 0, 0, 0, 48};
        for (unsigned s = 0; s < 16; ++s) {
            i.sync.channels[s] = infraPrio[s];
            i.sync.channelClasses[s] = 0;
        }
        i.sequenceConfigured = true;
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

        // Insert an observed peer with a light unicast packet at clockUS (no nativeCached, no heavy):
        const uint8_t peerAddr[6] = {0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0x01};
        auto &peer = i.device.awdlPeers.peers[0];
        peer.occupied = true;
        peer.nativeCached = false;
        memcpy(peer.address, peerAddr, 6);
        peer.lastSeenUS = clockUS;
        peer.lastUnicastDataUS = clockUS;
        i.device.awdlRadio.lastRXPayloadUS = clockUS;

        const uint64_t pktUS = clockUS;
        // At +1.8s (< 2.0s light cooldown): still blocked by ActivePeer + RXPayloadCooldown:
        while (clockUS < pktUS + 1800000ULL) {
            clockUS += i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            peer.lastSeenUS = clockUS;
            i.tick();
        }
        assert(!i.device.lastPolicy.unbindIdle);
        assert((i.device.awdlRadio.idleBlockMask & RadioState::IdleBlockActivePeer) != 0);
        assert((i.device.awdlRadio.idleBlockMask & RadioState::IdleBlockRXPayloadCooldown) != 0);

        // Advance past 2.0s light cooldown + 1.5s grace (= 3.5s) -> MUST unbind!
        bool unboundAfterLight = false;
        while (clockUS < pktUS + 4200000ULL) {
            clockUS += i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            peer.lastSeenUS = clockUS;
            i.tick();
            if (i.device.lastPolicy.unbindIdle) {
                unboundAfterLight = true;
                assert(i.device.awdlRadio.idleBlockMask == RadioState::IdleBlockNone);
                break;
            }
        }
        assert(unboundAfterLight);
        assert(i.device.awdlRadio.idleEligibleSinceUS > 0);

        // Trigger an AirDrop discovery immediateBroadcast while unbound:
        // MUST rebind immediately, reset idleEligibleSinceUS=0, and stay 100% bound for the full
        // 1.5s listen grace window so peer discovery replies arrive!
        auto payload = umiPayload();
        auto oob = broadcastRequest(payload, 0xffffffff, 0);
        assert(i.configureBroadcast(oob, false) == kIOReturnSuccess);
        clockUS += 500ULL;
        peer.lastSeenUS = clockUS;
        i.tick();
        assert(!i.device.lastPolicy.unbindIdle && i.device.awdlRadio.binding);
        assert((i.device.awdlRadio.idleBlockMask & RadioState::IdleBlockImmediateBroadcast) != 0);
        assert(i.device.awdlRadio.idleEligibleSinceUS == 0);

        // Stay 100% bound during the 1.2s listen window after the broadcast clears:
        const uint64_t listenStartUS = clockUS;
        while (clockUS < listenStartUS + 1200000ULL) {
            clockUS += i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            peer.lastSeenUS = clockUS;
            i.tick();
            assert(!i.device.lastPolicy.unbindIdle);
        }

        // After quiet > 1.5s grace, cleanly returns to >= 90% unbind with < 700 ms max AW gap!
        const uint64_t quietMeasureStartUS = listenStartUS + 2000000ULL;
        const uint64_t quietMeasureEndUS = quietMeasureStartUS + 8000000ULL;
        uint64_t unboundUS = 0, boundUS = 0;
        uint64_t lastAwStartUS = clockUS, maxAwGapUS = 0;
        while (clockUS < quietMeasureEndUS) {
            const uint64_t stepUS = i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            const uint64_t prevUS = clockUS;
            clockUS += stepUS;
            peer.lastSeenUS = clockUS;
            const size_t msgBefore = i.controller.messages.size();
            i.tick();
            if (clockUS >= quietMeasureStartUS) {
                const uint64_t dt = clockUS - prevUS;
                if (i.device.lastPolicy.unbindIdle) unboundUS += dt;
                else boundUS += dt;
                for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                    if (i.controller.messages[m].type == 41) {
                        const uint64_t gap = clockUS - lastAwStartUS;
                        if (gap > maxAwGapUS) maxAwGapUS = gap;
                        lastAwStartUS = clockUS;
                    }
                }
            } else {
                for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                    if (i.controller.messages[m].type == 41) lastAwStartUS = clockUS;
                }
            }
        }
        const double unbindFrac = double(unboundUS) / double(unboundUS + boundUS);
        assert(unbindFrac >= 0.90);
        assert(maxAwGapUS < 700000ULL);
        i.drain();
    }
    assert(!allocations);
    return 0;
}
"""
        )
        self.compile_run(tick_src)

    def test_v255_freestanding_kext_abi_zero_cxa_guard_symbols(self):
        probe_src = r"""
#include "AirportItlwm/AWDL/BlockAck.hpp"
#include "AirportItlwm/AWDL/TXBlockAck.hpp"
#include "AirportItlwm/AWDL/RadioTraits.hpp"
#include "AirportItlwm/AWDL/RadioState.hpp"

extern "C" uint32_t probeV255RadioAbi(uint64_t nowUS) {
    AirportAWDL::RadioState st = {};
    st.infraAssociated = true;
    st.infraRealtimeActive = true;
    AirportAWDL::RadioState::GrantPolicy pol = {};
    uint16_t svc = 149;
    const uint64_t cd = AirportAWDL::lightUnicastCooldownOf(st, nowUS);
    const bool unb = AirportAWDL::evaluateIdleUnbindOn(
        st, nowUS, 149, true, pol, svc, 0U, false);
    const uint32_t mask = AirportAWDL::idleBlockMaskOf(st);
    return mask + uint32_t(unb) + uint32_t(cd != 0);
}
"""
        with tempfile.TemporaryDirectory(prefix="v255-kext-abi-") as td:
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
