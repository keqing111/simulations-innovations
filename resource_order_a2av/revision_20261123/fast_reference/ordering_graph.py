"""Encode existing endpoint FIFO plans in the same event DAG as FAST.

Precedence is between *starts*, not between completions: free-slot selection is
dynamic in PacketDagRuntime, preserving pooled rather than modulo-C slots.
No sender may bypass an earlier unready message, including across local/WAN.
"""
from resource_order.simai import encode as encode_order
from .dependencies import topological_order


def build(plan, *, ranks, gpus):
    if type(gpus) is not int or gpus < 1 or ranks % gpus:
        raise ValueError('invalid hardware dimensions')
    _, commands, wire_map = encode_order(plan, ranks)
    positions = {}
    for line in commands.splitlines()[1:]:
        rank, stage, send, recv, peer = map(int, line.split(','))
        if send >= 0:
            positions[send] = stage
    original = {f.id: f for f in plan.messages}
    flows, nodes, previous_send, previous_receive = [], {}, {}, {}
    for wire, ident in wire_map.items():
        message = original[ident]
        flows.append(dict(id=wire, src=message.src, dst=message.dst, bytes=message.bytes,
                          phase='payload', stage=positions[wire], original_message_id=ident))
        credit = f'f{wire}:credit_send'
        release = f'f{wire}:data_release'
        deps = {
            'credit_send': [] if message.dst not in previous_receive else [previous_receive[message.dst]],
            'credit_arrive': [credit],
            'data_release': [f'f{wire}:credit_arrive'] +
                ([] if message.src not in previous_send else [previous_send[message.src]]),
            'data_ready': [release],
            'ack_done': [f'f{wire}:data_ready'],
        }
        for kind, parents in deps.items():
            nodes[f'f{wire}:{kind}'] = dict(kind=kind, flow=wire, after=parents)
        previous_send[message.src] = release
        previous_receive[message.dst] = credit
    nodes['payload_finished'] = dict(kind='gate', after=[f'f{f["id"]}:data_ready' for f in flows])
    nodes['transport_drained'] = dict(kind='gate', after=[f'f{f["id"]}:ack_done' for f in flows])
    graph = dict(flows=flows, nodes=nodes, servers=ranks//gpus, gpus=gpus,
                 scope='whole-message FIFO precedence with dynamic pooled slots', global_barrier=False)
    topological_order(graph)
    return graph
