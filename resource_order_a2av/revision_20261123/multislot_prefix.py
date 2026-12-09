"""Pooled FIFO prefix evaluator with explicit credit/data/ACK durations.

Three-field isolated costs preserve the original reverse=ACK convention.
Four-field costs supply an independent ACK delay: forward, credit, serial, ACK.
"""
import ctypes as c
import math
import weakref


def prefix_evaluator(cover,costs,library,*,slots):
    if type(slots) is not int or not 1<=slots<=1024:
        raise ValueError('invalid endpoint slots')
    n=len(cover[0]) if cover else 0;k=len(cover)
    if not n or any(len(row)!=n or any(v is not None and
                    (type(v) is not int or not 0<=v<n) for v in row) for row in cover):
        raise ValueError('invalid cover')
    for key,values in costs.items():
        if (len(key)!=2 or any(type(v) is not int or not 0<=v<n for v in key) or
                len(values) not in (3,4) or any(not math.isfinite(v) or v<0 for v in values)):
            raise ValueError('invalid isolated path costs')
    if library.multislot_prefix_abi()!=2:
        raise ValueError('incompatible multislot evaluator ABI')
    rows=(c.c_int*(n*k))(*(-1 if v is None else v for row in cover for v in row))
    expanded={key:tuple(value) if len(value)==4 else (*value,value[1]) for key,value in costs.items()}
    times=(c.c_double*(4*n*n))(*(v for src in range(n) for dst in range(n)
                                 for v in expanded.get((src,dst),(0.,0.,-1.,0.))))
    create=library.multislot_prefix_create
    create.argtypes=[c.c_int,c.c_int,c.c_int,c.POINTER(c.c_int),c.POINTER(c.c_double)]
    create.restype=c.c_void_p
    destroy=library.multislot_prefix_destroy;destroy.argtypes=[c.c_void_p];destroy.restype=None
    run=library.multislot_prefix_evaluate
    run.argtypes=[c.c_void_p,c.c_int,c.c_int,c.POINTER(c.c_ubyte),c.c_double];run.restype=c.c_double
    original=library.multislot_prefix_original;original.argtypes=[c.c_void_p];original.restype=c.c_double
    context=create(n,k,slots,rows,times)
    if not context:raise MemoryError('could not allocate multi-slot prefix states')

    def evaluate(a,b,cycle,cutoff=float('inf')):
        if not cleanup.alive:raise ValueError('closed prefix evaluator')
        cycle=tuple(cycle)
        if (type(a) is not int or type(b) is not int or not 0<=a<k or not 0<=b<k or
                len(set(cycle))!=len(cycle) or any(type(s) is not int or not 0<=s<n for s in cycle) or
                math.isnan(cutoff)):
            raise ValueError('invalid exchange or cutoff')
        mask=(c.c_ubyte*n)()
        for s in cycle:mask[s]=1
        return run(context,a,b,mask,cutoff)

    cleanup=weakref.finalize(evaluate,destroy,context)
    evaluate.close=cleanup
    evaluate.original_us=original(context)
    return evaluate
