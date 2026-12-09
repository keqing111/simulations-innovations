"""Source-derived FAST phase/buffer precedence, independent of transport timing.

This is not a CUDA emulator or a runnable ns-3 baseline. Event durations,
endpoint-slot arbitration and local-kernel transfer granularity are deliberately
not inferred here. Balance records for different remote destinations are
coalesced by local GPU pair, because the native launch performs one balance
collective, not a separate collective for each remote destination. All other
records stay intact; source-record IDs retain the byte provenance.
See EXECUTION_CONTRACT_ZH.md for the source mapping and remaining choices.
"""
from collections import defaultdict, deque


def build(exported, *, servers, gpus):
    if type(servers) is not int or type(gpus) is not int or servers < 1 or gpus < 1:
        raise ValueError('invalid hardware dimensions')
    n = servers * gpus
    flows, balance_pairs = [], {}
    for record, original in enumerate(exported['flows']):
        f = dict(original)
        if f['phase'] == 'balance':
            key = f['src'], f['dst']
            if key in balance_pairs:
                target = flows[balance_pairs[key]]
                target['bytes'] += f['bytes']; target['export_records'].append(record)
                continue
            balance_pairs[key] = len(flows)
            f['stage'] = -1  # one global balance collective, not a remote stage
        flows.append(dict(f, id=len(flows), export_records=[record]))
    stages = exported['stages']
    for k, stage in enumerate(stages):
        if (stage['stage'] != k or stage['quota'] <= 0 or
                sorted(stage['matching']) != list(range(servers))):
            raise ValueError('invalid native stage sequence')
    outgoing, incoming = {}, {}
    local = defaultdict(list)
    for f in flows:
        s, d, k, phase = f['src'], f['dst'], f['stage'], f['phase']
        if not (0 <= s < n and 0 <= d < n and s != d and f['bytes'] > 0):
            raise ValueError('invalid physical flow')
        if phase == 'inter':
            if not 0 <= k < len(stages) or s // gpus == d // gpus or s % gpus != d % gpus:
                raise ValueError('invalid inter-server channel')
            if stages[k]['matching'][s // gpus] != d // gpus:
                raise ValueError('flow differs from native matching')
            if (k, s) in outgoing or (k, d) in incoming:
                raise ValueError('duplicate stage/channel flow')
            outgoing[k, s] = f['id']; incoming[k, d] = f['id']
        elif phase in ('balance', 'intrinsic', 'dispatch'):
            if s // gpus != d // gpus:
                raise ValueError('local flow crosses servers')
            if phase == 'dispatch' and not 0 <= k < len(stages):
                raise ValueError('invalid dispatch stage')
            local[phase, s, k if phase == 'dispatch' else -1].append(f['id'])
        else:
            raise ValueError('unknown FAST phase')

    nodes = {}

    def event(flow, kind):
        return f'f{flow}:{kind}'

    def gate(name, dependencies=()):
        if name in nodes:
            raise ValueError('duplicate graph node')
        nodes[name] = dict(kind='gate', after=sorted(set(dependencies)))
        return name

    def add_flow(ident, send_after, receive_after=()):
        for kind, parents in (
            ('credit_send', receive_after),
            ('credit_arrive', [event(ident, 'credit_send')]),
            ('data_release', [event(ident, 'credit_arrive'), *send_after]),
            ('data_ready', [event(ident, 'data_release')]),
            ('ack_done', [event(ident, 'data_ready')]),
        ):
            key = event(ident, kind)
            if key in nodes:
                raise ValueError('physical flow scheduled twice')
            nodes[key] = dict(kind=kind, flow=ident, after=sorted(set(parents)))

    for rank in range(n):
        for ident in local['balance', rank, -1]:
            add_flow(ident, [])
    for rank in range(n):
        # Local stream finishes its own stores, then waits for balance arrivals
        # into this GPU, not for a global all-server balance barrier.
        touched = [f['id'] for f in flows if f['phase'] == 'balance' and
                   rank in (f['src'], f['dst'])]
        gate(f'balance:{rank}', [event(i, 'data_ready') for i in touched])
        for ident in local['intrinsic', rank, -1]:
            add_flow(ident, [f'balance:{rank}'])
        gate(f'intrinsic:{rank}', [f'balance:{rank}'] +
             [event(i, 'data_ready') for i in local['intrinsic', rank, -1]])

    last_credit = {}
    for k in range(len(stages)):
        for rank in range(n):
            recv = incoming.get((k, rank))
            gate(f'receive:{k}:{rank}', [] if recv is None else [event(recv, 'data_ready')])
            previous_local = f'intrinsic:{rank}' if k == 0 else f'dispatch:{k-1}:{rank}'
            local_ready = [previous_local, f'receive:{k}:{rank}']
            dispatch = local['dispatch', rank, k]
            if dispatch and recv is None:
                raise ValueError('dispatch without incoming channel data')
            for ident in dispatch:
                add_flow(ident, local_ready)
            gate(f'dispatch:{k}:{rank}', local_ready +
                 [event(i, 'data_ready') for i in dispatch])

            send = outgoing.get((k, rank))
            previous_send = f'balance:{rank}' if k == 0 else f'send:{k-1}:{rank}'
            if send is None:
                gate(f'send:{k}:{rank}', [previous_send])
                continue
            dest = flows[send]['dst']
            receive_after = []
            if k:
                receive_after.append(f'receive:{k-1}:{dest}')
            if k >= 2:
                receive_after.append(f'dispatch:{k-2}:{dest}')
            if dest in last_credit:
                receive_after.append(last_credit[dest])
            add_flow(send, [previous_send], receive_after)
            last_credit[dest] = event(send, 'credit_send')
            # ns-3 ACK is the chosen remote-completion proxy for quiet().
            gate(f'send:{k}:{rank}', [event(send, 'ack_done')])

    gate('payload_finished', [event(f['id'], 'data_ready') for f in flows])
    gate('transport_drained', [event(f['id'], 'ack_done') for f in flows])
    graph = dict(flows=flows, nodes=nodes, servers=servers, gpus=gpus,
                 stage_count=len(stages), global_barrier=False,
                 export_flow_count=len(exported['flows']),
                 scope='phase and double-buffer precedence only; no timing or slot arbitration')
    topological_order(graph)
    return graph


def topological_order(graph):
    """Validate references and acyclicity; deterministic FIFO traversal."""
    nodes = graph['nodes']
    degree, successors = {}, defaultdict(list)
    for name, node in nodes.items():
        if len(node['after']) != len(set(node['after'])):
            raise ValueError('duplicate graph dependency')
        degree[name] = len(node['after'])
        for parent in node['after']:
            if parent not in nodes:
                raise ValueError('unknown graph dependency: ' + parent)
            successors[parent].append(name)
    ready = deque(name for name in nodes if degree[name] == 0)
    result = []
    while ready:
        name = ready.popleft(); result.append(name)
        for child in successors[name]:
            degree[child] -= 1
            if not degree[child]:
                ready.append(child)
    if len(result) != len(nodes):
        raise ValueError('cyclic FAST phase dependencies')
    return result
