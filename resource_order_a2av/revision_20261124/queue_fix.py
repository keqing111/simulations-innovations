"""Prepare isolated queue constructor source; never overwrite original ns-3."""
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'.tools/backend-source-rebuild-02/source/src/network/utils/broadcom-egress-queue.cc'


def prepared_source(folder,*,rename_for_test=True):
    target=Path(folder)/'broadcom-egress-queue.cc'
    # Rename test-only type/log registrations to coexist with the loaded library.
    text=SOURCE.read_text()
    if rename_for_test:text=text.replace('BEgressQueue','IsolatedBEgressQueue')
    anchor='\t\tm_bytesInQueueTotal = 0;'
    if text.count(anchor)!=1:raise ValueError('queue constructor source changed')
    text=text.replace(anchor,anchor+'\n\t\tm_nBytes = m_nPackets = 0;\n'
        '\t\tm_nTotalReceivedBytes = m_nTotalReceivedPackets = 0;\n'
        '\t\tm_nTotalDroppedBytes = m_nTotalDroppedPackets = 0;\n\t\tm_qlast = 0;')
    with target.open('x') as stream:stream.write(text)
    return target
