"""Reversible queue steering, IRQ placement and multi-flow evidence checks."""
import csv
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
FLOWS=56
# P6 reference variants. FLASH AF_XDP-US binds one socket per stage on its own
# queue but only stage 0 polls an RX ring, so N queues exist and every flow is
# steered to queue 0 (stock ethtool n-tuple rules, no kernel change).
FLASH_US_STAGES={'flash_afxdp_us_fixed_2':2,'flash_afxdp_us_fixed_4':4}
AF_XDP_PORT_VARIANTS=('xdp_tx','flash_vanilla','combined_manager_native_only',
                      'dpdk2411_af_xdp_testpmd',*FLASH_US_STAGES)
REFERENCE_IRQ_CPU=31


def steering_queue(variant,flow,count):
    """DUT queue that a generator flow is steered to."""
    return 0 if variant in FLASH_US_STAGES else flow%count


def run(args):
    return subprocess.run([str(x) for x in args],check=True,text=True,capture_output=True).stdout


def save(path,value):
    temp=path.with_name(path.name+'.pending')
    temp.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
    temp.replace(path)


def flow_mac(base,index):
    values=[int(x,16) for x in base.split(':')]
    values[0]|=2;values[4]=0xc0;values[5]=index
    return ':'.join(f'{v:02x}' for v in values)


def verify_steering_listing(listing,source,destination,count,locations,variant=None):
    blocks=re.split(r'Filter:\s*(\d+)\s*\n',listing)
    observed={int(blocks[i]):blocks[i+1] for i in range(1,len(blocks),2)}
    if set(observed)!=set(locations):
        raise RuntimeError(f'hardware steering readback differs from requested rules: {len(observed)}/{len(locations)}')
    for f,location in enumerate(locations):
        block=observed[location].lower()
        if (f'src mac addr: {flow_mac(source,f)}' not in block or
            f'dest mac addr: {destination.lower()}' not in block or
            'ethertype: 0x88b5' not in block or
            not re.search(rf'Action:\s*Direct to queue {steering_queue(variant,f,count)}\s*(?:\n|$)',observed[location])):
            raise RuntimeError(f'hardware steering rule {location} does not match flow {f}')


def pause_parameters(listing):
    fields={}
    for key,parameter in [('Autonegotiate','autoneg'),('RX','rx'),('TX','tx')]:
        match=re.search(r'^'+key+r':\s*(on|off)\s*$',listing,re.M)
        if not match:raise RuntimeError(f'cannot read Ethernet PAUSE {key}')
        fields[parameter]=match.group(1)
    return fields


def verify_no_pause(state_dir):
    state=json.loads((state_dir/'capacity-steering.json').read_text())
    if not state.get('flow_control'):raise RuntimeError('missing flow-control preparation')
    observed={}
    for interface in state['flow_control']:
        observed[interface]=pause_parameters(run(['ethtool','-a',interface]))
        if observed[interface]['rx']!='off' or observed[interface]['tx']!='off':
            raise RuntimeError(f'Ethernet PAUSE was re-enabled: {interface}')
    save(state_dir.parent/'flow-control-readback.json',observed)
    return observed


def steered_roles(variant):
    return ['DUT_AF_XDP','DUT_DPDK'] if variant in ('kni_physical_recirculation','zero_copy_ipc_o2a') else [
        'DUT_AF_XDP' if variant in AF_XDP_PORT_VARIANTS else 'DUT_DPDK']


def prepare(output,config,variant):
    state_dir=output/'raw/state';state_path=state_dir/'capacity-steering.json'
    if state_path.exists():raise RuntimeError('refusing a second capacity steering preparation')
    # Validated before any host state changes.
    role_irq_overrides=irq_role_overrides(config,steered_roles(variant))
    state=dict(interfaces={},irq_affinities={},resume_daemons=[],queue_plan={},flow_control={},restored=False)
    save(state_path,state)
    # Pause only the existing affinity balancer while the owned point runs;
    # its exact PID/start time and prior state determine whether to resume it.
    for comm in Path('/proc').glob('[0-9]*/comm'):
        try:
            if comm.read_text().strip()!='irqbalance':continue
            pid=int(comm.parent.name);fields=(comm.parent/'stat').read_text().split()
            if fields[2] in ('T','t','Z'):continue
            state['resume_daemons'].append(dict(pid=pid,start=fields[21]))
            save(state_path,state);os.kill(pid,signal.SIGSTOP)
        except FileNotFoundError:continue
    for role in ('DUT_AF_XDP','DUT_DPDK','GEN_AF_XDP','GEN_DPDK'):
        interface=config[role]
        state['flow_control'][interface]=pause_parameters(run(['ethtool','-a',interface]))
        save(state_path,state)
        run(['ethtool','-A',interface,'autoneg','off','rx','off','tx','off'])
    verify_no_pause(state_dir)
    queues=int(config['BENCH_QUEUE_COUNT'])
    roles=steered_roles(variant)
    queue_roles={role:(queues if variant in ('xdp_tx','flash_vanilla') else FLASH_US_STAGES.get(variant,1))
                 for role in roles}
    interrupts=Path('/proc/interrupts').read_text().splitlines()
    for role,count in queue_roles.items():
        pci=config[role+'_PCI'];iface=config[role]
        plan={}
        for line in interrupts:
            if pci not in line:continue
            match=re.search(r'mlx5_comp(\d+)@',line)
            if not match or int(match.group(1))>=count:continue
            q=int(match.group(1));irq=int(line.split(':',1)[0])
            path=Path(f'/proc/irq/{irq}/smp_affinity_list')
            state['irq_affinities'][str(path)]=path.read_text().strip()
            cpu=24+q
            if variant=='flash_vanilla' and count==7:cpu=25+q
            if variant=='flash_vanilla' and count==1 and os.environ.get('BENCH_FLASH_SINGLE_QUEUE_IRQ_CPU')=='31':cpu=31
            if variant in ('combined_manager_native_only','combined_manager_onvm_only'):cpu=26
            if variant=='combined_manager_native_only' and os.environ.get('BENCH_NATIVE_NFS')=='2':cpu=31
            if variant=='kni_physical_recirculation':cpu=31
            if variant in FLASH_US_STAGES or variant=='dpdk2411_af_xdp_testpmd':cpu=REFERENCE_IRQ_CPU
            if variant in ('kni_physical_recirculation','zero_copy_ipc_o2a') and os.environ.get('BENCH_PAIRED_IRQ_CPU')=='23':cpu=23
            if os.environ.get('BENCH_DUT_IRQ_CPU'):
                cpu=int(os.environ['BENCH_DUT_IRQ_CPU'])
            if role in role_irq_overrides:cpu=role_irq_overrides[role]
            plan[str(q)]=dict(irq=irq,cpu=cpu)
            save(state_path,state);path.write_text(str(cpu)+'\n')
        if len(plan)!=count:raise RuntimeError(f'cannot map all active queue IRQs: {iface}: {plan}')
        state['queue_plan'][iface]=plan;save(state_path,state)
        if count==1:continue
        features=run(['ethtool','-k',iface])
        match=re.search(r'^ntuple-filters:\s+(on|off)',features,re.M)
        if not match:raise RuntimeError(f'no explicit n-tuple capability: {iface}')
        filters=run(['ethtool','-n',iface])
        if not re.search(r'Total 0 rules',filters):
            raise RuntimeError(f'refusing existing hardware steering rules on {iface}')
        state['interfaces'][iface]=dict(ntuple=match.group(1),locations=[])
        save(state_path,state);run(['ethtool','-K',iface,'ntuple','on'])
        source=Path('/sys/class/net/'+config['GEN_AF_XDP']+'/address').read_text().strip()
        destination=Path('/sys/class/net/'+iface+'/address').read_text().strip()
        for f in range(FLOWS):
            location=100+f
            # Register intended ownership before mutation so error cleanup is safe.
            state['interfaces'][iface]['locations'].append(location);save(state_path,state)
            run(['ethtool','-N',iface,'flow-type','ether','src',flow_mac(source,f),
                 'dst',destination,'proto','0x88b5','action',str(steering_queue(variant,f,count)),
                 'loc',str(location)])
        listing=run(['ethtool','-n',iface])
        (output/'raw'/f'capacity-steering-readback-{iface}.txt').write_text(listing)
        verify_steering_listing(listing,source,destination,count,state['interfaces'][iface]['locations'],variant)
    if os.environ.get('BENCH_ISOLATE_IRQS','1')=='1':
        isolate_other_irqs(state,state_path,config)
    save(state_path,state)
    resource_plan=dict(
        dut_cpus=config['DUT_BENCH_CPUS'],generator_cpus=config['GEN_BENCH_CPUS'],
        dut_queues=queues,generator_queues=int(config['BENCH_GEN_QUEUES']),flows=FLOWS,
        steering='explicit Ethernet-flow steering; one ordered sequence per flow',
        hardware_rule_readback_verified=bool(state['interfaces']),
        flow_to_dut_queue=[steering_queue(variant,f,FLASH_US_STAGES.get(variant,queues)) for f in range(FLOWS)],
        irq_plan=state['queue_plan'],datapath_changes=False)
    if role_irq_overrides:
        # Model test T2 (opt-in): record which role/port each override moved.
        resource_plan['irq_role_overrides']={role:dict(
            cpu=cpu,interface=config[role],pci=config[role+'_PCI'],
            manager_port=MANAGER_PORT_OF_ROLE[role],
            environment=IRQ_ROLE_ENVIRONMENT[role]) for role,cpu in sorted(role_irq_overrides.items())}
    save(output/'raw/capacity-resource-plan.json',resource_plan)
    return state


# The manager binds -d DUT_AF_XDP as Port 0 (native AF_XDP chain) and
# -D DUT_DPDK as Port 1 (ONVM compatibility side); see bench/manager/*/run.sh.
# In the O2A crossing, traffic enters on Port 1 (DUT_DPDK) and leaves on
# Port 0 (DUT_AF_XDP), so Port 0's queue IRQ is the DUT_AF_XDP one.
MANAGER_PORT_OF_ROLE={'DUT_AF_XDP':'port0','DUT_DPDK':'port1'}
IRQ_ROLE_ENVIRONMENT={'DUT_AF_XDP':'BENCH_DUT_AF_XDP_IRQ_CPU','DUT_DPDK':'BENCH_DUT_DPDK_IRQ_CPU'}


def irq_role_overrides(config,roles):
    """Per-role IRQ CPU overrides (model test T2); they win over BENCH_DUT_IRQ_CPU.

    Only roles this variant actually steers are accepted, and the CPU must lie
    in the measured DUT set (measure_point rejects IRQ work outside it).
    """
    overrides={}
    for role,name in IRQ_ROLE_ENVIRONMENT.items():
        text=os.environ.get(name,'')
        if not text:continue
        if role not in roles:
            raise RuntimeError(f'{name} set, but this variant steers no {role} queue IRQ')
        if not text.isdigit():raise RuntimeError(f'{name} must be a CPU number')
        cpu=int(text)
        if cpu not in cpu_list(config['DUT_BENCH_CPUS']):
            raise RuntimeError(f'{name}={cpu} lies outside DUT_BENCH_CPUS={config["DUT_BENCH_CPUS"]}')
        overrides[role]=cpu
    return overrides


def cpu_list(text):
    result=set()
    for part in text.strip().split(','):
        if not part:continue
        lo,_,hi=part.partition('-');result.update(range(int(lo),int(hi or lo)+1))
    return result


def isolate_other_irqs(state,state_path,config):
    """Move every other movable IRQ off the DUT and generator CPUs for this point.

    irqbalance is already paused, so the placement holds until restore(),
    which writes back every affinity recorded in state['irq_affinities'].
    """
    bench=cpu_list(config['DUT_BENCH_CPUS'])|cpu_list(config['GEN_BENCH_CPUS'])
    planned={str(entry['irq']) for plan in state['queue_plan'].values() for entry in plan.values()}
    # Network IRQs stay where they are, except the generator ports' (which
    # DPDK polls): DUT NIC IRQ work must remain inside the measured DUT CPU
    # set, and the management NIC is never touched.
    generators={config['GEN_AF_XDP'],config['GEN_DPDK']}
    for device in Path('/sys/class/net').iterdir():
        if device.name not in generators and (device/'device/msi_irqs').is_dir():
            planned.update(entry.name for entry in (device/'device/msi_irqs').iterdir())
    housekeeping=sorted(set(range(os.cpu_count()))-bench)
    moved=[]
    for directory in Path('/proc/irq').iterdir():
        path=directory/'smp_affinity_list'
        if not directory.name.isdigit() or directory.name in planned or not path.exists():continue
        try:current=path.read_text().strip()
        except OSError:continue
        if not cpu_list(current)&bench:continue
        target=sorted(cpu_list(current)-bench) or housekeeping
        state['irq_affinities'].setdefault(str(path),current);save(state_path,state)
        try:
            path.write_text(','.join(map(str,target))+'\n');moved.append(int(directory.name))
        except OSError:
            # Per-CPU and kernel-managed IRQs refuse new affinities; leave them.
            del state['irq_affinities'][str(path)];save(state_path,state)
    state['isolated_irqs']=sorted(moved)


def restore(state_dir):
    path=state_dir/'capacity-steering.json'
    if not path.exists():return
    state=json.loads(path.read_text())
    if state['restored']:return
    errors=[]
    try:
        for iface,record in state['interfaces'].items():
            for location in reversed(record['locations']):
                result=subprocess.run(['ethtool','-N',iface,'delete',str(location)],capture_output=True,text=True)
                if result.returncode:
                    # A failed creation can leave its pre-registered location absent.
                    listing=run(['ethtool','-n',iface])
                    if re.search(rf'Filter:\s*{location}\b',listing):errors.append(f'{iface}: rule {location}')
            try:run(['ethtool','-K',iface,'ntuple',record['ntuple']])
            except subprocess.CalledProcessError:errors.append(f'{iface}: feature restoration')
            listing=run(['ethtool','-n',iface])
            if any(re.search(rf'Filter:\s*{location}\b',listing) for location in record['locations']):
                errors.append(f'{iface}: owned steering rule remains')
            features=run(['ethtool','-k',iface])
            if not re.search(r'^ntuple-filters:\s+'+record['ntuple']+r'\b',features,re.M):
                errors.append(f'{iface}: n-tuple feature differs from snapshot')
        for filename,value in state['irq_affinities'].items():
            try:
                Path(filename).write_text(value+'\n')
                if Path(filename).read_text().strip()!=value:errors.append(filename)
            except OSError:errors.append(filename)
        for interface,parameters in state.get('flow_control',{}).items():
            try:
                run(['ethtool','-A',interface,'autoneg',parameters['autoneg'],'rx',parameters['rx'],'tx',parameters['tx']])
                if pause_parameters(run(['ethtool','-a',interface]))!=parameters:
                    errors.append(f'{interface}: PAUSE restoration mismatch')
            except (subprocess.CalledProcessError,RuntimeError):errors.append(f'{interface}: PAUSE restoration failed')
    finally:
        for item in state['resume_daemons']:
            proc=Path('/proc')/str(item['pid'])
            try:
                if (proc/'stat').read_text().split()[21]==item['start'] and (proc/'comm').read_text().strip()=='irqbalance':
                    os.kill(item['pid'],signal.SIGCONT)
            except FileNotFoundError:pass
    if errors:raise RuntimeError('capacity state restoration failed: '+', '.join(errors))
    state['restored']=True;save(path,state)


def audit_flows(directory,result,audit_bitmap,samples):
    errors=[]
    flows=json.loads((directory/'flow-results.json').read_text())
    if len(flows)!=result['flows'] or {f['flow'] for f in flows}!=set(range(result['flows'])):
        return ['missing or duplicated flow records']
    totals={key:sum(f[key] for f in flows) for key in (
        'offered_packets','received_packets','warmup_offered_packets','warmup_received_packets','latency_samples')}
    if any(result.get(key)!=value for key,value in totals.items()):errors.append('aggregate/flow counter mismatch')
    by_id={f['flow']:f for f in flows}
    bitmaps={}
    for f in flows:
        if Path(f['bitmap']).name!=f['bitmap']:raise ValueError('invalid bitmap path')
        blob=(directory/f['bitmap']).read_bytes();bitmaps[f['flow']]=blob
        errors.extend(f"flow {f['flow']}: {error}" for error in audit_bitmap(blob,f))
        if f['offered_packets']==0:errors.append(f"flow {f['flow']} was not offered")
        if f['generator_queue']!=f['flow']%result['queues']:errors.append('flow/queue assignment mismatch')
    with (directory/'latency-samples.csv').open() as stream:
        records=list(csv.DictReader(stream))
    identities=set()
    sample_counts={flow:0 for flow in by_id}
    if len(records)!=len(samples):errors.append('raw sample identity count mismatch')
    for record in records:
        flow=int(record['flow']);sequence=int(record['sequence']);identity=(flow,sequence)
        if flow not in by_id:errors.append('unknown sampled flow');continue
        f=by_id[flow]
        sample_counts[flow]+=1
        if identity in identities or sequence%result['sample_stride'] or not (
            f['warmup_offered_packets']<=sequence<f['warmup_offered_packets']+f['offered_packets']):
            errors.append('invalid raw per-flow sample identity')
        blob=bitmaps[flow]
        if sequence<0 or sequence//8>=len(blob) or not (blob[sequence//8] & (1<<(sequence%8))):
            errors.append('sample identity absent from received bitmap')
        identities.add(identity)
    if any(sample_counts[flow]!=f['latency_samples'] for flow,f in by_id.items()):
        errors.append('per-flow raw sample count mismatch')
    if sorted(float(r['latency_us']) for r in records)!=samples:errors.append('raw sample value mismatch')
    return sorted(set(errors))


def audit_low_rate_queue_balance(directory,variant,count):
    plan=json.loads((directory/'raw/capacity-resource-plan.json').read_text())
    interface=next(iter(plan['irq_plan']))
    snapshots=[]
    for name in ('paper-nic-measurement-before.json','paper-nic-after.json'):
        snapshots.append(json.loads((directory/'raw'/name).read_text())['interfaces'][interface]['ethtool']['statistics'])
    suffix='xdp_tx_xmit' if variant=='xdp_tx' else 'xsk_xdp_redirect'
    deltas=[snapshots[1][f'rx{q}_{suffix}']-snapshots[0][f'rx{q}_{suffix}'] for q in range(count)]
    mean=sum(deltas)/count
    passed=mean>0 and min(deltas)>=.8*mean and max(deltas)<=1.2*mean
    evidence=dict(counter_suffix=suffix,packets_per_queue=deltas,
                  criterion='every queue within 20% of equal-share mean at low offered rate',passed=passed)
    save(directory/'raw/queue-balance-check.json',evidence)
    if not passed:raise RuntimeError(f'low-rate hardware queue distribution is not balanced: {deltas}')
    return evidence


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='restore':raise SystemExit('usage: capacity_support.py restore STATE_DIR')
    restore(Path(sys.argv[2]))
