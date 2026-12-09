"""Common packet transport for FAST DAGs and ordinary FIFO plans.

The same pools, physical routes, DCQCN configuration and packet backend apply
to both. Do not compare split-pool results to historical shared-pool numbers
as if only the scheduling algorithm had changed.
"""
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace

from resource_order.model import Message, Plan
from resource_order.simai import prepare, validate_fct
from .build_backend import digest
from .dependencies import topological_order
from .graph_io import encode

EVENTS = ('credit_send', 'credit_arrive', 'data_release', 'data_ready', 'ack_done')


def prepare_physical(messages, network, root):
    """Reuse network setup, but preserve every FAST physical QP separately.

    The frozen Plan validates unsplit demands, so duplicate endpoint pairs are
    correctly forbidden there. FAST may revisit a pair in several phases or
    fragments. Aggregate only to prepare identical topology/config/workload;
    replace the packet inputs with all original physical flows before launch.
    Command slots satisfy the legacy ABI validator, not execution dependencies:
    GraphRuntimeAdapter executes graph.txt instead.
    """
    totals = {}
    for f in messages:
        totals[f.src, f.dst] = totals.get((f.src, f.dst), 0) + f.bytes
    aggregate = tuple(Message(i, s, d, size) for i, ((s, d), size) in enumerate(totals.items()))
    prepare(Plan.from_order(aggregate, range(len(aggregate))), network, root)
    rows, send, receive, last_send, last_receive = [], {}, {}, {}, {}
    count = 0
    for f in messages:
        slot = 1 + max(last_send.get(f.src, -1), last_receive.get(f.dst, -1))
        last_send[f.src] = last_receive[f.dst] = slot
        send[slot, f.src] = receive[slot, f.dst] = f.id
        count = max(count, slot + 1)
        rows.append(f'{f.src},{f.dst},{f.bytes},0')
    commands = [f'{network.gpu_count},{count},0,0']
    for slot in range(count):
        for rank in range(network.gpu_count):
            commands.append(f'{rank},{slot},{send.get((slot,rank),-1)},'
                            f'{receive.get((slot,rank),-1)},{rank}')
    mapping = {f.id:f.id for f in messages}
    (root/'schedule.csv').write_text('\n'.join(rows)+'\n')
    (root/'commands.csv').write_text('\n'.join(commands)+'\n')
    (root/'plan.json').write_text(json.dumps(dict(messages=[vars(f) for f in messages],
        order=list(mapping), wire_to_message=mapping), indent=2)+'\n')
    return mapping


def audit(graph, rows, *, remote_slots, local_slots, pool_mode):
    flows = {f['id']:f for f in graph['flows']}
    events, active_s, active_r, peaks = {}, {}, {}, dict(local_send=0, local_receive=0, remote_send=0, remote_receive=0)
    begins, ends, previous = [], [], -1
    for row in rows:
        t, kind, ident = int(row['time_ns']), row['event'], int(row['flow_id'])
        if t < previous:
            raise ValueError('event times decreased')
        previous = t
        if kind == 'begin':
            begins.append(t)
        elif kind == 'finished':
            ends.append(t)
        if kind not in EVENTS or ident < 0:
            continue
        if ident not in flows or (ident,kind) in events:
            raise ValueError('unknown/duplicate physical-flow event')
        f = flows[ident]
        receiving = kind in ('credit_send', 'data_ready')
        if int(row['rank']) != f['dst' if receiving else 'src'] or int(row['stage']) != f['stage']:
            raise ValueError('event metadata differs from graph')
        plane = 'local' if pool_mode == 'split' and f['src']//graph['gpus'] == f['dst']//graph['gpus'] else 'remote'
        capacity = local_slots if plane == 'local' else remote_slots
        send, recv = (f['src'],plane), (f['dst'],plane)
        events[ident,kind] = t
        if kind == 'credit_send':
            active_r.setdefault(recv,set()).add(ident)
        elif kind == 'data_release':
            active_s.setdefault(send,set()).add(ident)
        elif kind == 'data_ready':
            if ident not in active_r.get(recv,set()):
                raise ValueError('receive without reservation')
            active_r[recv].remove(ident)
        elif kind == 'ack_done':
            if ident not in active_s.get(send,set()):
                raise ValueError('ACK without active sender')
            active_s[send].remove(ident)
        for suffix, active, key in (('send',active_s,send),('receive',active_r,recv)):
            count = len(active.get(key,set()))
            if count > capacity:
                raise ValueError('slot capacity exceeded')
            peaks[plane+'_'+suffix] = max(peaks[plane+'_'+suffix],count)
    if len(begins)!=1 or len(ends)!=1 or any(active_s.values()) or any(active_r.values()):
        raise ValueError('incomplete operation or leaked slots')
    if len(events) != len(flows)*len(EVENTS):
        raise ValueError('incomplete physical-flow event coverage')
    times = {}
    for name in topological_order(graph):
        node = graph['nodes'][name]
        minimum = max((times[p] for p in node['after']), default=begins[0])
        t = minimum if node['kind'] == 'gate' else events[node['flow'], node['kind']]
        if not begins[0] <= minimum <= t <= ends[0]:
            raise ValueError('graph dependency violated: '+name)
        times[name] = t
    # An all-zero demand has no payload or ACKs to wait for. The runtime still
    # emits begin/finished, and all graph/slot checks above must still pass.
    return dict(delivery_ns=max((events[i,'data_ready'] for i in flows), default=begins[0])-begins[0],
                ack_drain_ns=max((events[i,'ack_done'] for i in flows), default=begins[0])-begins[0],
                physical_messages=len(flows), physical_bytes=sum(f['bytes'] for f in flows.values()),
                peak_slots=peaks)


def run(graph, network, root, binary, *, remote_slots, local_slots, pool_mode='split', timeout_s=120,
        network_library=None):
    root, binary = Path(root).resolve(), Path(binary).resolve()
    if root.exists():
        raise ValueError('fresh output directory required; no overwrite or retry')
    if network.gpu_count != graph['servers']*graph['gpus'] or network.gpus_per_server != graph['gpus']:
        raise ValueError('graph and physical topology differ')
    text, _ = encode(graph, remote_slots=remote_slots, local_slots=local_slots, pool_mode=pool_mode)
    build = json.loads((binary.parent/'manifest.json').read_text())
    if build['status'] != 'built' or digest(binary) != build['binary_sha256']:
        raise ValueError('invalid graph backend build')
    messages = [Message(f['id'], f['src'], f['dst'], f['bytes']) for f in graph['flows']]
    if [f.id for f in messages] != list(range(len(messages))):
        raise ValueError('wire IDs must be contiguous in physical-flow order')
    mapping = prepare_physical(messages, network, root)
    (root/'graph.txt').write_text(text)
    (root/'graph.json').write_text(json.dumps(graph, indent=2)+'\n')
    env = {k:v for k,v in os.environ.items() if not k.startswith('SIMAI_') and k not in
           ('AS_SEND_LAT','NS_ATTRIBUTE_DEFAULT','NS_GLOBAL_VALUE')}
    env.update(SIMAI_NCCL_VERSION='v2.30', SIMAI_NATIVE_FAST_FILE=str(root/'commands.csv'),
               SIMAI_STATIC_ROUTES=str(root/'routes.csv'), SIMAI_PACKET_DAG_FILE=str(root/'graph.txt'), AS_SEND_LAT='0')
    ports, monitored = {u:0 for u in network.adjacency}, []
    for u,v in sorted(network.links):
        if u >= v:
            continue
        for node in (u,v):
            ports[node] += 1
            if node >= network.gpu_count:
                monitored.append(f'{node}:{ports[node]}')
    env['SIMAI_NATIVE_WAN_PORTS'] = ','.join(monitored)
    command = [str(binary), '-t','0','-n',str(root/'topology.txt'),'-c',str(root/'ns3.conf'),
               '-w',str(root/'workload.txt'),'-s',str(root/'schedule.csv')]
    result = dict(status='running', command=command, pool_mode=pool_mode,
                  remote_slots=remote_slots, local_slots=local_slots,
                  graph_sha256=digest(root/'graph.txt'), backend_sha256=build['binary_sha256'],
                  adapter_sha256=digest(__file__), libraries=build['libraries'])
    result.update(topology_sha256=digest(root/'topology.txt'),routes_sha256=digest(root/'routes.csv'),
                  simulation_config_sha256=hashlib.sha256(
                      (root/'ns3.conf').read_text().replace(str(root),'{OUTPUT}').encode()).hexdigest())
    start = time.monotonic()
    try:
        for path, expected in build['libraries'].items():
            if digest(path) != expected:
                raise ValueError('linked network library changed')
        if network_library is not None:
            from revision_20261124.queue_loader import configure
            env,result['libraries'],result['queue_fix']=configure(binary,build,network_library,env)
        with (root/'stdout.log').open('x') as out, (root/'stderr.log').open('x') as err:
            completed = subprocess.run(command, cwd=root, env=env, stdout=out, stderr=err, timeout=timeout_s)
        result['returncode'] = completed.returncode
        if completed.returncode:
            raise ValueError('network backend returned nonzero status')
        with (root/'commands.csv.events.csv').open() as stream:
            result.update(audit(graph, list(csv.DictReader(stream)), remote_slots=remote_slots,
                                local_slots=local_slots, pool_mode=pool_mode))
        validate_fct(SimpleNamespace(messages=messages), mapping, (root/'fct.txt').read_text().splitlines())
        expected = {tuple(map(int,line.split(','))) for line in (root/'routes.csv').read_text().splitlines()}
        applied = {tuple(map(int,line.split(','))) for line in (root/'routes.csv.applied.csv').read_text().splitlines()}
        if not applied <= expected:
            raise ValueError('unexpected physical route')
        for flow in messages:
            for src,dst in ((flow.src,flow.dst),(flow.dst,flow.src)):
                if any((u,dst,v) not in applied for u,v in network.path(src,dst)):
                    raise ValueError('unverified fixed physical route')
        result['status'] = 'success'
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        result.update(status='failed', error=repr(exc))
    result['wall_s'] = time.monotonic()-start
    (root/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result
