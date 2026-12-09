"""Lossless text ABI for the dependency graph; no scheduling/timing changes."""
from .dependencies import topological_order

KINDS = ('gate', 'credit_send', 'credit_arrive', 'data_release', 'data_ready', 'ack_done')


def encode(graph, *, remote_slots, local_slots, pool_mode='split'):
    if type(remote_slots) is not int or type(local_slots) is not int or min(remote_slots, local_slots) < 1:
        raise ValueError('positive integer slot capacities required')
    if pool_mode not in ('split', 'shared'):
        raise ValueError('unknown endpoint pool mode')
    topological_order(graph)
    # Keep builder insertion order, NOT topological sorting: IDs explicitly
    # define the event executor's deterministic priority among ready events.
    ids = {name: i for i, name in enumerate(graph['nodes'])}
    rows = [f'packet-dag-v1 {graph["servers"]*graph["gpus"]} {graph["gpus"]} '
            f'{remote_slots} {local_slots} {pool_mode} {len(graph["flows"])} {len(ids)}']
    for flow in graph['flows']:
        rows.append(f'{flow["id"]} {flow["src"]} {flow["dst"]} {flow["stage"]}')
    for name, node in graph['nodes'].items():
        parents = [ids[p] for p in node['after']]
        rows.append(' '.join(map(str, [ids[name], KINDS.index(node['kind']),
                                     node.get('flow', -1), len(parents), *parents])))
    return '\n'.join(rows)+'\n', ids
