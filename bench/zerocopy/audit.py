"""Zero-copy ownership and four-hop workload gates, retaining legitimate DUT loss.

With BENCH_CROSSING_COPY=1 (control experiment E1) the O2A crossing must instead
copy every handed-off packet; the socket, frame-conservation and NF gates are
unchanged.
"""
import os

SOCKET_ERRORS=('invalid_frame_returns','duplicate_frame_returns','wrong_slice_returns',
               'illegal_frame_transitions','kernel_rx_invalid_descs','kernel_tx_invalid_descs','unsupported_mbuf')

def audit_records(records,variant,delivered,native_nfs=2,onvm_nfs=2):
    if not 1 <= native_nfs <= 8 or not 1 <= onvm_nfs <= 8:
        raise ValueError("NF counts must be 1..8")
    errors=[];sockets=[r for r in records if 'port' in r]
    frames=[r for r in records if r.get('frame_audit')]
    if not sockets:errors.append('zero-copy audit: socket records absent')
    for r in sockets:
        if r.get('zero_copy') is not True:errors.append('zero-copy audit: socket not zero-copy')
        for field in SOCKET_ERRORS:
            if r.get(field)!=0:errors.append(f'zero-copy audit: {r.get("port")} {field}')
        for field in ('copy_rx_packets','copy_tx_packets','copy_rx_bytes','copy_tx_bytes'):
            if r.get(field)!=0:errors.append(f'zero-copy audit: payload activity {field}')
    if not frames and variant in ('combined_manager_onvm_only','zero_copy_ipc_o2a'):
        errors.append('zero-copy audit: shutdown conservation record absent')
    for r in frames:
        if any(r.get(k)!=0 for k in ('unaccounted','overcounted','tx_inflight')):
            errors.append('zero-copy audit: shutdown frame conservation failed')
        if r.get('frames',0)<=0 or r.get('free',-1)+r.get('kernel_fill',-1)!=r['frames']:
            errors.append('zero-copy audit: frame totals inconsistent')
    stages={}
    for name,expected in (('native_nf',tuple(range(native_nfs))),
                          ('onvm_nf',tuple(range(1,onvm_nfs+1)))):
        selected={}
        for r in records:
            if name in r and (r[name] not in selected or r.get('rx_packets',0)>=selected[r[name]].get('rx_packets',0)):
                selected[r[name]]=r
        stages[name]=selected
        needed=(name=='native_nf' and variant in ('combined_manager_native_only','kni_physical_recirculation','zero_copy_ipc_o2a')) or (
            name=='onvm_nf' and variant in ('combined_manager_onvm_only','zero_copy_ipc_o2a'))
        if needed:
            if set(selected)!=set(expected):errors.append('zero-copy audit: NF identities '+name)
            for i,r in selected.items():
                if any(r.get(k,-1)<delivered for k in ('rx_packets','tx_packets')):
                    errors.append(f'zero-copy audit: {name} {i} counters do not cover delivered packets')
                if name=='native_nf' and (r.get('benchmark_packets',-1)<delivered or r.get('benchmark_hop_failures')!=0):
                    errors.append(f'zero-copy audit: native NF {i} controlled hop accounting')
    crosses=[r for r in records if r.get('crosschain_ready')]
    cross=None
    copy_crossing=os.environ.get('BENCH_CROSSING_COPY')=='1'
    if copy_crossing and variant!='zero_copy_ipc_o2a':
        errors.append('zero-copy audit: copying crossing requested for a variant without a crossing')
    if variant=='zero_copy_ipc_o2a':
        if {r['port'] for r in sockets}!={'port0','port1'}:errors.append('zero-copy audit: both ports required')
        if not crosses:errors.append('zero-copy audit: IPC records absent')
        expected=dict(mode='o2a',unsupported_mbuf=0,malformed_desc=0,wrong_owner_slice=0,hop_guard_rejects=0,
                      a2o_enqueued=0,a2o_dequeued=0)
        expected.update(dict(handoff_mechanism='copy',handoff_zero_copy_packets=0) if copy_crossing else
                        dict(handoff_mechanism='zero-copy',handoff_copy_packets=0,handoff_copy_bytes=0,
                             benchmark_handoff_copy_packets=0,benchmark_handoff_copy_bytes=0))
        for r in crosses:
            for field,value in expected.items():
                if r.get(field)!=value:errors.append('zero-copy audit: IPC '+field)
        if crosses:
            cross=crosses[-1]
            if cross.get('benchmark_dpdk_to_afxdp_handoffs',-1)<delivered:
                errors.append('zero-copy audit: controlled IPC handoffs do not cover delivered packets')
            if cross.get('o2a_depth')!=0 or cross.get('a2o_depth')!=0 or cross.get('o2a_enqueued')!=cross.get('o2a_dequeued'):
                errors.append('zero-copy audit: IPC queues not drained')
            if copy_crossing:
                if cross.get('handoff_copy_packets',-1)<cross.get('handoff_packets',0) or \
                        cross.get('benchmark_handoff_copy_packets',-1)<cross.get('benchmark_dpdk_to_afxdp_handoffs',0):
                    errors.append('zero-copy audit: copying-crossing coverage')
            elif cross.get('handoff_zero_copy_packets',-1)<cross.get('handoff_packets',0):
                errors.append('zero-copy audit: zero-copy handoff coverage')
        if not frames or frames[-1].get('frames')!=65536:errors.append('zero-copy audit: full two-slice UMEM required')
    return sorted(set(errors)),dict(variant=variant,delivered_including_warmup=delivered,
        crossing_handoff='copy' if copy_crossing else 'zero-copy',
        frames=frames,allocator='pinned mbuf pool' if frames else 'native-only ring allocator; pinned-pool audit not applicable',
        final_crosschain=cross,stages={k:list(v.values()) for k,v in stages.items()})
