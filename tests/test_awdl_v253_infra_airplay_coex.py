"""Ground-truth regressions for v2.5.3 infra AirPlay 2 / PTP coexistence:
1. FIX-1 (COEX-AWDL-1 / PHY-BUG-1): RadioState::updateInfraRealtime activates on AC_VI + AC_VO
   (>= 10 pkt/s, 5.0 s hold grace, immune to BE/BK traffic). While associated with active
   infraRealtimeActive and zero AWDL peers/data/BA/LLW-RT on live Infra Priority schedule
   [48 48 149 0 0 0 0 48 6 48 149 48 0 0 0 48] (zeroSlots=7, idleOrInfraSlots=13), unbind
   Binding 1 / PHY 1 for >= 93% of ticks and wall-clock time after 1.5 s grace, probing 5 GHz
   social channels (149/44) for <= 24 ms (waking cleanly via timer at probe end) with zero
   cross-band Ch 6 retunes, keeping AVAILABILITY_WINDOW_START max gap strictly below
   IO80211AWDLPeerManager::monitorAWEvents' 1,025 ms watchdog, rebinding in < 1 ms on any
   OOB/peer/LLW trigger, while preserving Preview 112 behavior when infraRealtimeActive == false.
2. FIX-3 (COEX-RXBA-1): Infra (IWX_STATION_ID) RX BA reorder aging uses 25 ms for AC_VI/AC_VO
   (TID 4..7) while preserving 100 ms for BE/BK (TID 0..3), 40 ms for AWDL, and 8 ms for LLW.
3. FIX-4 (en1 Ierrs cleanup): While awdlRadio.mac is active in STA mode, silently drop all
   non-AWDL < 24-byte 802.11 CTL frames (VHT NDPA, BFRP, PS-Poll, CF-End, HE Trigger, Control
   Wrapper, non-AWDL BAR) and >= 24-byte foreign-BSS protected MGT frames before hardware crypto,
   adding 0 to inputErrors while preserving AWDL BAR delivery and AP-BSS PMF management frames.
"""
import re
import unittest

import test_awdl_preview82 as p82
import test_awdl_preview112 as p112
import test_awdl_preview116_infra as p116
import test_regressions as support
from iwx_firmware import declarations, receive_diagnostics
from test_offline import definition


class V253InfraAirPlayCoexRegressions(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v253_fix1_infra_realtime_idle_unbind_probe_watchdog_and_instant_rebind(self):
        tick_src = p112._tick_harness(
            r"""
int main() {
    // Part A: RadioState::updateInfraRealtime unit checks
    {
        RadioState st = {};
        uint64_t t = 10000000ULL;
        uint64_t pkts = 1000ULL;
        assert(!st.updateInfraRealtime(t, pkts));
        // Slow traffic (5 pkt/s) must NOT activate:
        for (unsigned sec = 0; sec < 3; ++sec) {
            t += 1000000ULL;
            pkts += 5ULL;
            assert(!st.updateInfraRealtime(t, pkts));
        }
        // Paused HomePod mini PTP (16 pkt/s) MUST activate and hold for 5.0 s:
        t += 1000000ULL;
        pkts += 16ULL;
        assert(st.updateInfraRealtime(t, pkts));
        // Stop traffic: stays active through t + 4.9 s, expires at t + 5.0 s:
        assert(st.updateInfraRealtime(t + 4900000ULL, pkts));
        assert(!st.updateInfraRealtime(t + 5000000ULL, pkts));
        // Active AirPlay 2 burst (150 pkt/s in 5 ms ticks) activates within < 100 ms:
        const uint64_t burstStart = t + 5100000ULL;
        bool activated = false;
        for (unsigned step = 1; step <= 20; ++step) {
            pkts += 1ULL;
            if (st.updateInfraRealtime(burstStart + uint64_t(step) * 5000ULL, pkts)) {
                activated = true;
                break;
            }
        }
        assert(activated);
        // Counter reset / wrap must not underflow or falsely trigger after hold expires:
        const uint64_t afterHold = burstStart + 6000000ULL;
        assert(!st.updateInfraRealtime(afterHold, 5ULL));
        assert(!st.updateInfraRealtime(afterHold + 1000000ULL, 5ULL));
        // clearInfraRealtime resets cleanly:
        st.updateInfraRealtime(afterHold + 2000000ULL, 25ULL);
        assert(st.infraRealtimeActive);
        st.clearInfraRealtime();
        assert(!st.infraRealtimeActive && !st.infraRealtimeSampled);
    }

    // Part B: Live Sequoia Infra Priority schedule [48 48 149 0 0 0 0 48 6 48 149 48 0 0 0 48]
    //         under infraRealtimeActive with timer-driven ticks (exact IOTimerEventSource wakeup).
    {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        i.device.awdlRadio.listener = true;
        i.device.awdlRadio.binding = true;
        i.device.com.ns_nstate = IEEE80211_S_RUN;
        i.device.awdlRadio.infraChannel = 48;

        const uint16_t liveSched[16] = {48, 48, 149, 0, 0, 0, 0, 48, 6, 48, 149, 48, 0, 0, 0, 48};
        for (unsigned s = 0; s < 16; ++s) {
            i.sync.channels[s] = liveSched[s];
            i.sync.channelClasses[s] = 0;
        }
        i.sequenceConfigured = true;

        // First verify infraRealtimeActive == false stays bound and parks 0-slots during its 3.0s grace:
        unsigned preUnbinds = 0, preParkInfra = 0;
        i.device.onService = [&]() {
            if (i.device.lastPolicy.unbindIdle) ++preUnbinds;
            if (i.device.lastPolicy.parkIdleOnInfra) ++preParkInfra;
        };
        i.tick();
        assert(i.running);
        for (unsigned step = 0; step < 32; ++step) {
            clockUS = i.sync.epochUS + uint64_t(step) * 65536ULL + 4000ULL;
            i.tick();
        }
        assert(preUnbinds == 0 && preParkInfra == 14); // 2 cycles * 7 zero-slots within 3.0s grace

        // Now enable sustained AC_VI/AC_VO AirPlay/PTP traffic (~32 pkt/s):
        uint64_t viVoPkts = 0;
        i.device.awdlRadio.updateInfraRealtime(clockUS, viVoPkts);
        clockUS += 500000ULL;
        viVoPkts += 20ULL;
        assert(i.device.awdlRadio.updateInfraRealtime(clockUS, viVoPkts));

        // Run through 1.5 s idle grace + 12 s steady-state driven by i.timer->delayUS:
        uint64_t steadyStartUS = clockUS + 2200000ULL;
        uint64_t endSimUS = steadyStartUS + 12000000ULL;

        unsigned steadyUnbindTicks = 0, steadyBoundTicks = 0;
        uint64_t steadyUnbindUS = 0, steadyBoundUS = 0;
        unsigned ch6Probes = 0, ch149Probes = 0, ch48Probes = 0;
        bool wasBound = i.device.awdlRadio.binding;
        uint64_t currentProbeStartUS = 0;
        uint64_t maxProbeDurUS = 0;
        unsigned completedProbes = 0;
        uint64_t lastAwStartUS = clockUS;
        uint64_t maxAwStartGapUS = 0;
        unsigned steadyAwStarts = 0;
        unsigned steadyPsfOrMif = 0;

        i.device.onService = [&]() {
            if (i.device.lastPolicy.unbindIdle) {
                i.device.awdlRadio.binding = false;
                i.device.awdlRadio.idleUnbound = true;
            } else {
                i.device.awdlRadio.binding = true;
                i.device.awdlRadio.idleUnbound = false;
            }
        };

        while (clockUS < endSimUS) {
            const uint64_t stepUS = i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            const uint64_t prevUS = clockUS;
            clockUS += stepUS;
            // Feed ~32 pkt/s VI/VO traffic (1 pkt every ~31 ms):
            if ((clockUS / 31250ULL) != (prevUS / 31250ULL)) {
                viVoPkts += 1ULL;
            }
            assert(i.device.awdlRadio.updateInfraRealtime(clockUS, viVoPkts));

            const size_t msgBefore = i.controller.messages.size();
            const size_t bcastBefore = i.device.broadcastFrames.size();
            i.tick();

            const bool isBound = !i.device.lastPolicy.unbindIdle;
            if (clockUS >= steadyStartUS) {
                if (isBound) {
                    ++steadyBoundTicks;
                    steadyBoundUS += stepUS;
                    if (!wasBound) {
                        currentProbeStartUS = clockUS;
                        if (i.device.awdlRadio.channel == 149) ++ch149Probes;
                        else if (i.device.awdlRadio.channel == 6) ++ch6Probes;
                        else if (i.device.awdlRadio.channel == 48) ++ch48Probes;
                    }
                } else {
                    ++steadyUnbindTicks;
                    steadyUnbindUS += stepUS;
                    if (wasBound && currentProbeStartUS) {
                        const uint64_t dur = clockUS - currentProbeStartUS;
                        if (dur > maxProbeDurUS) maxProbeDurUS = dur;
                        ++completedProbes;
                        currentProbeStartUS = 0;
                    }
                }
                for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                    if (i.controller.messages[m].type == 41) {
                        const uint64_t gap = clockUS - lastAwStartUS;
                        if (gap > maxAwStartGapUS) maxAwStartGapUS = gap;
                        lastAwStartUS = clockUS;
                        ++steadyAwStarts;
                    }
                }
                steadyPsfOrMif += unsigned(i.device.broadcastFrames.size() - bcastBefore);
            } else {
                for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                    if (i.controller.messages[m].type == 41)
                        lastAwStartUS = clockUS;
                }
            }
            wasBound = isBound;
        }

        // Verify >= 93% unbound ticks AND >= 93% unbound wall-clock time:
        const unsigned totalTicks = steadyUnbindTicks + steadyBoundTicks;
        assert(totalTicks > 1000);
        assert(steadyUnbindTicks * 100 >= totalTicks * 93);
        assert(steadyUnbindUS * 100 >= (steadyUnbindUS + steadyBoundUS) * 93);
        // Verify 5 GHz Ch 149 probes only, ZERO cross-band Ch 6 and ZERO Ch 48 probes:
        assert(completedProbes >= 20 && ch149Probes >= 20);
        assert(ch6Probes == 0 && ch48Probes == 0);
        // Verify every probe unbound promptly via timer (<= 25 ms, strictly < 35.75 ms PTP limit):
        assert(maxProbeDurUS > 0 && maxProbeDurUS <= 25000ULL);
        // Verify AVAILABILITY_WINDOW_START gap strictly below monitorAWEvents 1,025 ms watchdog:
        assert(steadyAwStarts >= 20);
        assert(maxAwStartGapUS < 700000ULL);
        // Verify PSF/MIF announcements still transmit during probes:
        assert(steadyPsfOrMif >= 10);

        // Ensure we are currently unbound before testing instant < 1 ms rebind triggers:
        while (!i.device.lastPolicy.unbindIdle) {
            clockUS += i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            i.tick();
        }
        assert(i.device.lastPolicy.unbindIdle && !i.device.awdlRadio.binding);

        // Trigger 1: OOB broadcast request -> instant < 1 ms rebind!
        auto payload = umiPayload();
        auto oob = broadcastRequest(payload, 0xffffffff, 0);
        assert(i.configureBroadcast(oob, false) == kIOReturnSuccess);
        clockUS += 500ULL;
        i.tick();
        assert(!i.device.lastPolicy.unbindIdle && i.device.awdlRadio.binding);
        i.immediateBroadcast.size = 0;

        // Re-enter unbound state after 1.5 s grace:
        for (unsigned k = 0; k < 400; ++k) {
            clockUS += 5000ULL;
            viVoPkts += 1ULL;
            i.device.awdlRadio.updateInfraRealtime(clockUS, viVoPkts);
            i.tick();
            if (i.device.lastPolicy.unbindIdle) break;
        }
        assert(i.device.lastPolicy.unbindIdle && !i.device.awdlRadio.binding);

        // Trigger 2: Active Continuity peer -> instant < 1 ms rebind (keep liveSched intact)!
        const uint8_t peerAddr[6] = {2, 0, 0, 0, 0, 0x44};
        {
            SyncEngine sender;
            sender.start(peerAddr, 149, clockUS);
            uint8_t bytes[512];
            Advertisement adv = {};
            const size_t advSz = sender.action(bytes, sizeof(bytes), clockUS, true, nullptr, 0);
            assert(parseMPDU(bytes, advSz, adv) == ParseResult::Valid);
            assert(i.device.awdlPeers.update(peerAddr, i.address.octet, adv, clockUS, 149, -40));
        }
        auto *peer = i.device.awdlPeers.find(peerAddr, clockUS);
        assert(peer);
        peer->lastUnicastDataUS = clockUS;
        clockUS += 500ULL;
        i.tick();
        assert(!i.device.lastPolicy.unbindIdle && i.device.awdlRadio.binding);
        peer->occupied = false;

        // Re-enter unbound state:
        for (unsigned k = 0; k < 400; ++k) {
            clockUS += 5000ULL;
            viVoPkts += 1ULL;
            i.device.awdlRadio.updateInfraRealtime(clockUS, viVoPkts);
            i.tick();
            if (i.device.lastPolicy.unbindIdle) break;
        }
        assert(i.device.lastPolicy.unbindIdle && !i.device.awdlRadio.binding);

        // Trigger 3: LLW realtime session -> instant < 1 ms rebind!
        i.llwActive = true;
        i.llwParamsEnabled = true;
        clockUS += 500ULL;
        i.tick();
        assert(!i.device.lastPolicy.unbindIdle && i.device.awdlRadio.binding);

        i.drain();
        assert(!allocations);
    }

    // Part C: Single-5G-social schedule [48 48 149 0 0 0 0 0 6 0 0 0 0 0 0 0] falls back to Ch 6
    //         so AVAILABILITY_WINDOW_START gap STILL stays strictly < 1,025 ms watchdog.
    {
        clockUS = 50000000ULL;
        AirportItlwmAWDLInterface i;
        i.device.awdlRadio.listener = true;
        i.device.awdlRadio.binding = true;
        i.device.com.ns_nstate = IEEE80211_S_RUN;
        i.device.awdlRadio.infraChannel = 48;
        const uint16_t single5G[16] = {48, 48, 149, 0, 0, 0, 0, 0, 6, 0, 0, 0, 0, 0, 0, 0};
        for (unsigned s = 0; s < 16; ++s) {
            i.sync.channels[s] = single5G[s];
            i.sync.channelClasses[s] = 0;
        }
        i.sequenceConfigured = true;
        i.tick();

        uint64_t pkts = 0;
        i.device.awdlRadio.updateInfraRealtime(clockUS, pkts);
        clockUS += 500000ULL;
        pkts += 20ULL;
        assert(i.device.awdlRadio.updateInfraRealtime(clockUS, pkts));

        const uint64_t steadyStart = clockUS + 2200000ULL;
        const uint64_t simEnd = steadyStart + 6000000ULL;
        uint64_t lastAwStart = clockUS;
        uint64_t maxGap = 0;
        unsigned ch6Hits = 0;
        bool wasBound = true;
        i.device.onService = [&]() {
            i.device.awdlRadio.binding = !i.device.lastPolicy.unbindIdle;
        };
        while (clockUS < simEnd) {
            const uint64_t stepUS = i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            clockUS += stepUS;
            pkts += 1ULL;
            i.device.awdlRadio.updateInfraRealtime(clockUS, pkts);
            const size_t msgBefore = i.controller.messages.size();
            i.tick();
            const bool isBound = !i.device.lastPolicy.unbindIdle;
            if (clockUS >= steadyStart) {
                if (isBound && !wasBound && i.device.awdlRadio.channel == 6) ++ch6Hits;
                for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                    if (i.controller.messages[m].type == 41) {
                        const uint64_t gap = clockUS - lastAwStart;
                        if (gap > maxGap) maxGap = gap;
                        lastAwStart = clockUS;
                    }
                }
            } else {
                for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                    if (i.controller.messages[m].type == 41) lastAwStart = clockUS;
                }
            }
            wasBound = isBound;
        }
        assert(ch6Hits >= 4);
        assert(maxGap < 800000ULL); // Strictly below 1,025 ms monitorAWEvents watchdog!
        i.drain();
        assert(!allocations);
    }
    return 0;
}
""",
            extra_defs=("continuityMediaActive",),
        ).replace(
            "void tick();",
            "void tick();\n    bool continuityMediaActive() const;",
        ).replace(
            "Radio() {awdlRadio.widthMHz=20;}",
            "bool rxBA=false;\n    bool awdlHasRXBA() const {return rxBA;}\n    Radio() {awdlRadio.widthMHz=20;}",
        )
        self.compile_run(tick_src)

    def test_v253_fix3_infra_vi_vo_rxba_25ms_and_be_bk_awdl_llw_preserved(self):
        extra = p116.INFRA_HELPERS + r"""
static_assert(RX_REORDER_BUF_TIMEOUT_MQ_USEC == 100000ULL,
              "BE/BK default macro must remain 100 ms");

int main() {
    // 1. Infra TID 4..7 (AC_VI / AC_VO) MUST arm at +25 ms and release at +25 ms:
    for (uint8_t tid : {uint8_t(4), uint8_t(5), uint8_t(6), uint8_t(7)}) {
        ItlIwx d;
        const unsigned baid = startInfra(d, tid, 100, 64);
        auto &buf = d.com.sc_rxba_data[baid].reorder_buf;
        const uint64_t t0 = nowUS;

        auto p101 = infraPacket(d, tid, 101, 4000 + tid);
        receiveInfra(d, p101.get(), baid, 101, 100);
        assert(d.apDelivered.empty());
        assert(buf.num_stored == 1);
        assert(buf.reorder_timer->deadline == t0 + 25000ULL);

        // Two-gap test on AC_VI/AC_VO: p103 arrives at t0 + 4 ms -> keeps t0 + 25 ms deadline,
        // then after p101 expires at t0 + 25 ms, re-arms for remaining 4 ms (t0 + 29 ms)!
        nowUS = t0 + 4000ULL;
        auto p103 = infraPacket(d, tid, 103, 5000 + tid);
        receiveInfra(d, p103.get(), baid, 103, 100);
        assert(buf.reorder_timer->deadline == t0 + 25000ULL);

        fireReorderTimer(buf);
        assert((d.apDelivered == std::vector<uint16_t>{uint16_t(4000 + tid)}));
        assert(buf.head_sn == 102 && buf.num_stored == 1);
        assert(buf.reorder_timer->deadline == t0 + 29000ULL);

        fireReorderTimer(buf);
        assert((d.apDelivered == std::vector<uint16_t>{uint16_t(4000 + tid), uint16_t(5000 + tid)}));
        assert(buf.head_sn == 104 && buf.num_stored == 0 && !timeout_pending(&buf.reorder_timer));
        assert(p101->frees == 1 && p103->frees == 1);
    }

    // 2. Infra TID 0..3 (BE / BK) MUST stay at 100 ms:
    for (uint8_t tid : {uint8_t(0), uint8_t(1), uint8_t(2), uint8_t(3)}) {
        ItlIwx d;
        const unsigned baid = startInfra(d, tid, 200, 64);
        auto &buf = d.com.sc_rxba_data[baid].reorder_buf;
        const uint64_t t0 = nowUS;
        auto p201 = infraPacket(d, tid, 201, 6000 + tid);
        receiveInfra(d, p201.get(), baid, 201, 200);
        assert(buf.reorder_timer->deadline == t0 + 100000ULL);
        fireReorderTimer(buf);
        assert((d.apDelivered == std::vector<uint16_t>{uint16_t(6000 + tid)}) && p201->frees == 1);
    }

    // 3. AWDL DataTID (sta_id != IWX_STATION_ID, tid=0) keeps 40 ms and LLW (tid=7) keeps 8 ms:
    {
        ItlIwx d;
        BlockAckRequest r0 = request(d, 0, 0, 300);
        BlockAckRequest r7 = request(d, 0, 7, 400);
        const unsigned b0 = start(d, r0);
        const unsigned b7 = start(d, r7);
        const uint64_t t0 = nowUS;

        auto awdlPkt = packet(d, r0, 301, 0xaa);
        receive(d, awdlPkt.get(), b0, 301, 300);
        assert(d.com.sc_rxba_data[b0].reorder_buf.reorder_timer->deadline == t0 + 40000ULL);

        auto llwPkt = packet(d, r7, 401, 0xbb);
        receive(d, llwPkt.get(), b7, 401, 400);
        assert(d.com.sc_rxba_data[b7].reorder_buf.reorder_timer->deadline == t0 + 8000ULL);

        fireReorderTimer(d.com.sc_rxba_data[b7].reorder_buf);
        assert(llwPkt->frees == 1);
        fireReorderTimer(d.com.sc_rxba_data[b0].reorder_buf);
        assert(awdlPkt->frees == 1);
        assert(!d.clearAWDLBlockAck());
    }
    return 0;
}
"""
        self.compile_run(p116._build_infra_ba_harness(extra))

    def test_v253_fix4_silent_ctl_and_foreign_protected_mgt_preserve_ap_pmf_and_awdl_bar(self):
        source = (support.ROOT / "tests/fixtures/awdl_ap_crypto.cpp").read_text()
        source = source.replace("// RX DIAGNOSTIC DECLARATIONS", receive_diagnostics())
        header = "itl80211/openbsd/net80211/ieee80211.h"
        input_path = "itl80211/openbsd/net80211/ieee80211_input.c"
        driver = "itlwm/hal_iwx/ItlIwx.cpp"
        routines = "\n".join(definition(header, name) for name in (
            "ieee80211_has_seq", "ieee80211_has_addr4", "ieee80211_has_qos",
            "ieee80211_has_htc", "ieee80211_get_qos"))
        routines += "\n" + definition(input_path, "ieee80211_get_hdrlen")
        source = source.replace("// HEADER ROUTINES", routines)
        routines = definition("itl80211/openbsd/net80211/ieee80211_crypto.c", "ieee80211_get_rxkey")
        routines += "\n" + definition("itl80211/openbsd/net80211/ieee80211_crypto_ccmp.c",
                                      "ieee80211_ccmp_get_pn")
        routines += "\n" + definition(input_path, "ieee80211_input_hwdecrypt")
        routines += "\n" + definition(input_path, "ieee80211_sta_foreign_disconnect")
        source = source.replace("// NET80211 CRYPTO", routines)
        routines = "\n".join(definition(driver, "ItlIwx::" + name) for name in (
            "observeAWDLReceiveDescriptor", "formatAWDLReceiveDiagnostics", "iwx_rx_mpdu_mq",
            "receiveAWDL", "iwx_rxmq_get_signal_strength",
            "iwx_rx_hwdecrypt", "iwx_detect_duplicate", "iwx_ccmp_decap", "iwx_rx_frame"))
        source = source.replace("// DRIVER ROUTINES", routines)
        source = source.replace(
            "bool receiveAWDLReordered(mbuf_t,iwx_rx_mpdu_desc *,mbuf_list *) { return false; }",
            "unsigned awdlBarClaims = 0;\n"
            "    bool receiveAWDLReordered(mbuf_t m, iwx_rx_mpdu_desc *, mbuf_list *) {\n"
            "        if (m->length == 20 && (m->data[0] & 0xfcU) == 0x84U &&\n"
            "            AirportAWDL::sameAddress(m->data + 4, awdlRadio.address)) {\n"
            "            ++awdlBarClaims;\n"
            "            mbuf_freem(m);\n"
            "            return true;\n"
            "        }\n"
            "        return false;\n"
            "    }",
        )
        active = re.sub(r"#if NBPFILTER > 0\n.*?#endif", "", source, flags=re.S)
        source = source.replace("// FIRMWARE DECLARATIONS", declarations(
            ("iwx_rx_mpdu_desc_v1", "iwx_rx_mpdu_desc_v3", "iwx_rx_mpdu_desc", "iwx_rxq_dup_data"), active))

        test_body = r"""
    ItlIwx d;
    auto &ic = d.com.sc_ic;
    const uint8_t awdlAddr[6] = {0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee};
    const uint8_t foreignBssid[6] = {0x02, 0x99, 0x88, 0x77, 0x66, 0x55};
    AirportAWDL::copyAddress(d.awdlRadio.address, awdlAddr);

    auto sendRaw = [&](std::vector<uint8_t> frame, unsigned status, bool pad = false) {
        const size_t descSz = IWX_RX_DESC_SIZE_V1;
        std::vector<uint8_t> bytes(descSz + frame.size(), 0);
        auto desc = reinterpret_cast<iwx_rx_mpdu_desc *>(bytes.data());
        desc->status = status;
        desc->mpdu_len = uint16_t(frame.size());
        desc->mac_flags2 = pad ? IWX_RX_MPDU_MFLG2_PAD : 0;
        desc->v1.channel = 48;
        desc->v1.energy_a = 40;
        std::memcpy(bytes.data() + descSz, frame.data(), frame.size());
        Packet m = {bytes.data(), bytes.size(), bytes.size()};
        activeIC = &ic;
        d.com.sc_device_family = IWX_DEVICE_FAMILY_22000;
        d.iwx_rx_mpdu_mq(&d.com, &m, desc, bytes.size(), nullptr);
        assert(m.frees == 1 && !ic.ap.node.references);
    };

    const unsigned crcOk = IWX_RX_MPDU_RES_STATUS_CRC_OK | IWX_RX_MPDU_RES_STATUS_OVERRUN_OK;

    // 1. All < 24-byte non-AWDL 802.11 CTL subtypes add 0 to inputErrors and is_rx_tooshort:
    struct CtlCase { uint8_t fc0; size_t len; bool pad; };
    const CtlCase ctlCases[] = {
        {0x54, 21, false}, // VHT NDPA
        {0x44, 17, false}, // Beamforming Report Poll
        {0xa4, 16, false}, // PS-Poll
        {0xe4, 16, false}, // CF-End
        {0xf4, 16, false}, // CF-End+Ack
        {0x24, 20, false}, // HE Trigger
        {0x74, 16, false}, // Control Wrapper
        {0x84, 20, false}, // Non-AWDL BAR (foreign RA)
        {0x84, 22, true},  // Padded non-AWDL BAR (foreign RA)
        {0xd4, 10, false}, // ACK
        {0xc4, 10, false}, // CTS
        {0xb4, 16, false}, // RTS
    };
    for (const auto &c : ctlCases) {
        std::vector<uint8_t> f(c.len, 0);
        f[0] = c.fc0;
        AirportAWDL::copyAddress(f.data() + 4, foreignBssid);
        sendRaw(f, crcOk, c.pad);
    }
    assert(ic.ifp.stats.inputErrors == 0);
    assert(ic.ic_stats.is_rx_tooshort == 2); // Only the 2 non-AWDL BAR (0x84) cases bump is_rx_tooshort
    assert(d.awdlBarClaims == 0);

    // 2. AWDL-addressed BAR (20B unpadded and 22B hardware-padded) MUST still be delivered:
    {
        std::vector<uint8_t> bar20(20, 0);
        bar20[0] = 0x84;
        AirportAWDL::copyAddress(bar20.data() + 4, awdlAddr);
        sendRaw(bar20, crcOk, false);
        assert(d.awdlBarClaims == 1);

        std::vector<uint8_t> bar22(22, 0);
        bar22[0] = 0x84;
        AirportAWDL::copyAddress(bar22.data() + 4, awdlAddr);
        sendRaw(bar22, crcOk, true);
        assert(d.awdlBarClaims == 2);
        assert(ic.ifp.stats.inputErrors == 0 && ic.ic_stats.is_rx_tooshort == 2);
    }

    // 3. Truly truncated non-CTL frame (16B Data) STILL increments inputErrors and is_rx_tooshort:
    {
        std::vector<uint8_t> runtData(16, 0);
        runtData[0] = 0x08;
        sendRaw(runtData, crcOk, false);
        assert(ic.ifp.stats.inputErrors == 1 && ic.ic_stats.is_rx_tooshort == 3);
    }

    // 4. >= 24-byte foreign-BSS protected management frames (Action, Auth, SA-Query) MUST NOT
    //    reach iwx_rx_hwdecrypt() or increment inputErrors / is_ccmp_dec_errs:
    const uint64_t wrongBssBefore = ic.ic_stats.is_rx_wrongbss;
    for (uint8_t fc0 : {uint8_t(0xd0), uint8_t(0xb0), uint8_t(0xc0)}) {
        std::vector<uint8_t> fmgt(40, 0);
        fmgt[0] = fc0;
        fmgt[1] = IEEE80211_FC1_PROTECTED;
        AirportAWDL::copyAddress(fmgt.data() + 4, foreignBssid);
        AirportAWDL::copyAddress(fmgt.data() + 10, foreignBssid);
        AirportAWDL::copyAddress(fmgt.data() + 16, foreignBssid); // addr3 = foreign BSSID
        sendRaw(fmgt, crcOk, false);
    }
    assert(ic.ifp.stats.inputErrors == 1);
    assert(ic.ic_stats.is_ccmp_dec_errs == 0);
    assert(ic.ic_stats.is_rx_wrongbss == wrongBssBefore + 3);
    assert(ic.ifp.management.empty());

    // 5. AP-BSS protected management frame (PMF Action, addr3 == AP BSSID) MUST still be accepted:
    {
        std::vector<uint8_t> apPmf(40, 0);
        apPmf[0] = 0xd0; // Action
        apPmf[1] = IEEE80211_FC1_PROTECTED;
        AirportAWDL::copyAddress(apPmf.data() + 4, ic.ic_myaddr);
        AirportAWDL::copyAddress(apPmf.data() + 10, ic.ic_bss->ni_bssid);
        AirportAWDL::copyAddress(apPmf.data() + 16, ic.ic_bss->ni_bssid); // addr3 = AP BSSID
        apPmf[24] = 1; apPmf[27] = IEEE80211_WEP_EXTIV; // CCMP IV PN=1
        sendRaw(apPmf, good, false);
        assert(ic.ifp.management.size() == 1);
        assert(ic.ifp.stats.inputErrors == 1);
        assert(ic.ic_stats.is_ccmp_dec_errs == 0);
    }
"""
        self.compile_run(source.replace("// TEST ENTRY", test_body))


if __name__ == "__main__":
    unittest.main()
