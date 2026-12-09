"""Manual frozen-plan ns-3 RNG check; not part of unittest discovery.

Replays verified packet inputs without invoking a planner. Run 1 must reproduce
the original exactly before any other run is launched. No backend/core edits.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from resource_order.model import Message, Plan
from resource_order.simai import validate_events, validate_fct


INPUTS = ('plan.json', 'schedule.csv', 'commands.csv', 'routes.csv',
          'topology.txt', 'workload.txt', 'flow.txt', 'trace.txt', 'ns3.conf')


def transport_inputs(config, topology, *, rp_timer_us=None, gpu_link_gbps=None):
    """Sensitivity controls, not tuning: change one physical/config quantity.

    A GPU-link change affects both local transfers and source line-rate bursts;
    it is NOT an isolated QP-rate experiment. Only already configured ECN rates
    are accepted, so no implicit threshold/default changes can occur.
    """
    if rp_timer_us is not None:
        if type(rp_timer_us) is not int or rp_timer_us <= 0:
            raise ValueError('positive integer timer required')
        rows=config.splitlines(); found=[i for i,s in enumerate(rows) if s.startswith('RP_TIMER ')]
        if len(found)!=1:raise ValueError('unique RP_TIMER required')
        rows[found[0]]=f'RP_TIMER {rp_timer_us}';config='\n'.join(rows)+'\n'
    if gpu_link_gbps is not None:
        if type(gpu_link_gbps) is not int or gpu_link_gbps<=0:
            raise ValueError('positive integer GPU link rate required')
        rate=gpu_link_gbps*10**9
        for key in ('KMIN_MAP','KMAX_MAP','PMAX_MAP'):
            matches=[s.split() for s in config.splitlines() if s.startswith(key+' ')]
            if len(matches)!=1 or str(rate) not in matches[0][2::2]:
                raise ValueError('new rate has no explicit ECN thresholds')
        rows=topology.splitlines();header=rows[0].split()
        gpu_count=int(header[1])*int(header[2]);changed=set()
        for i in range(2,len(rows)):
            parts=rows[i].split();a,b=map(int,parts[:2])
            if a<gpu_count or b<gpu_count:
                if (a<gpu_count)==(b<gpu_count):raise ValueError('unexpected GPU link')
                changed.add(min(a,b));parts[2]=f'{gpu_link_gbps}Gbps';rows[i]=' '.join(parts)
        if changed!=set(range(gpu_count)):raise ValueError('incomplete GPU links')
        topology='\n'.join(rows)+'\n'
    return config,topology


def replay(source, destination, rng_run, timeout_s=180, *, rp_timer_us=None, gpu_link_gbps=None):
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if type(rng_run) is not int or rng_run < 1:
        raise ValueError('positive integer RNG run required')
    if destination.exists():
        raise ValueError('new output directory required')
    original = json.loads((source / 'result.json').read_text())
    if original['status'] != 'success':
        raise ValueError('source is not a verified successful run')
    for name, expected in original['backend_sha256'].items():
        if hashlib.sha256(Path(name).read_bytes()).hexdigest() != expected:
            raise ValueError('backend changed since source run')
    destination.mkdir(parents=True)
    hashes = {}
    for name in INPUTS:
        data = (source / name).read_bytes()
        hashes[name] = hashlib.sha256(data).hexdigest()
        if name == 'ns3.conf':
            data = data.replace(str(source).encode(), str(destination).encode())
        (destination / name).write_bytes(data)
    config,topology=transport_inputs((destination/'ns3.conf').read_text(),
        (destination/'topology.txt').read_text(),rp_timer_us=rp_timer_us,gpu_link_gbps=gpu_link_gbps)
    (destination/'ns3.conf').write_text(config);(destination/'topology.txt').write_text(topology)
    p = json.loads((source / 'plan.json').read_text())
    plan = Plan.from_order([Message(**f) for f in p['messages']], p['order'])
    mapping = {int(k): v for k, v in p['wire_to_message'].items()}
    n = int((source / 'commands.csv').read_text().split(',')[0])
    ports = {}; monitored = []
    for line in (source / 'topology.txt').read_text().splitlines()[2:]:
        for node in map(int, line.split()[:2]):
            ports[node] = ports.get(node, 0) + 1
            if node >= n:
                monitored.append(f'{node}:{ports[node]}')
    env = {k: v for k, v in os.environ.items() if not k.startswith('SIMAI_')
           and k not in ('AS_SEND_LAT', 'NS_ATTRIBUTE_DEFAULT', 'NS_GLOBAL_VALUE')}
    controlled = dict(SIMAI_NCCL_VERSION='v2.30',
                      SIMAI_NATIVE_FAST_FILE=str(destination / 'commands.csv'),
                      SIMAI_STATIC_ROUTES=str(destination / 'routes.csv'),
                      SIMAI_NATIVE_WAN_PORTS=','.join(monitored),
                      AS_SEND_LAT=str(original['send_latency_ns']),
                      NS_GLOBAL_VALUE=f'RngSeed=1;RngRun={rng_run}')
    env.update(controlled)
    command = [x.replace(str(source), str(destination)) for x in original['command']]
    record = dict(status='running', source=str(source), command=command,
                  source_inputs_sha256=hashes, backend_sha256=original['backend_sha256'],
                  environment=controlled, rng_seed=1, rng_run=rng_run,
                  source_delivery_ns=original['delivery_ns'], timeout_s=timeout_s)
    record['transport_override']=dict(rp_timer_us=rp_timer_us,gpu_link_gbps=gpu_link_gbps)
    record['prepared_inputs_sha256']={name:hashlib.sha256((destination/name).read_bytes()).hexdigest() for name in INPUTS}
    started = time.monotonic()
    try:
        with (destination / 'stdout.log').open('w') as out, (destination / 'stderr.log').open('w') as err:
            done = subprocess.run(command, cwd=destination, env=env, stdout=out,
                                  stderr=err, timeout=timeout_s)
        record['returncode'] = done.returncode
        if done.returncode:
            raise ValueError('nonzero backend exit')
        with (destination / 'commands.csv.events.csv').open() as f:
            metrics = validate_events(plan, mapping, list(csv.DictReader(f)))
        validate_fct(plan, mapping, (destination / 'fct.txt').read_text().splitlines())
        applied = set((destination / 'routes.csv.applied.csv').read_text().splitlines())
        expected = set((source / 'routes.csv.applied.csv').read_text().splitlines())
        if applied != expected:
            raise ValueError('applied routing changed')
        record.update(metrics)
        if rng_run == 1 and rp_timer_us is None and gpu_link_gbps is None and (metrics['delivery_ns'] != original['delivery_ns'] or
                             metrics['ack_drain_ns'] != original['ack_drain_ns']):
            raise ValueError('Run 1 did not exactly reproduce original timing')
        record['status'] = 'success'
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        record.update(status='failed', error=str(exc))
    record['wall_s'] = time.monotonic() - started
    (destination / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
    return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sources', type=Path, nargs='+', required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'manifest.json').write_text(json.dumps(dict(
        sources=[str(x.resolve()) for x in args.sources], runs=[1, 2, 3],
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()), indent=2) + '\n')
    records = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for rng in (1, 2, 3):
            jobs = [pool.submit(replay, source, args.output / f'source-{i}-rng-{rng}', rng)
                    for i, source in enumerate(args.sources)]
            batch = [job.result() for job in jobs]
            records.extend(batch)
            (args.output / 'summary.json').write_text(json.dumps(records, indent=2) + '\n')
            print(json.dumps([dict(source=r['source'], rng_run=r['rng_run'], status=r['status'],
                                   delivery_ns=r.get('delivery_ns'), error=r.get('error')) for r in batch]), flush=True)
            if any(r['status'] != 'success' for r in batch):
                raise SystemExit('Failed check; no subsequent RNG runs launched')


if __name__ == '__main__':
    main()
