"""Optional exact-order resource replay prototype; not used by frozen planners."""
import ctypes as c
import math
import weakref


def capacity_evaluator(cover, work, library):
    """Return evaluate(a,b,source_mask); no matching search or approximate gains.

    work is the very same per-pair tuple consumed by proxy_from_work. Its double
    values, per-resource addition order and group sum order are unchanged.
    An empty mask evaluates the unmodified cover. The caller owns legality of
    exchanges; shape, bounds, and finite nonnegative costs are checked here.
    """
    cover=tuple(tuple(row) for row in cover)
    n=len(cover[0]) if cover else 0;k=len(cover)
    if n==0 or any(len(row)!=n or any(v is not None and
            (type(v) is not int or not 0<=v<n) for v in row) for row in cover):
        raise ValueError('invalid capacity cover')
    if any(type(s) is not int or type(d) is not int or not 0<=s<n or not 0<=d<n
           for s,d in work):
        raise ValueError('work endpoint outside cover')
    resources={};offsets=[0];edges=[];values=[]
    for s in range(n):
        for d in range(n):
            for edge,value in work.get((s,d),()):
                value=float(value)
                if not math.isfinite(value) or value<0:
                    raise ValueError('resource work must be finite and nonnegative')
                if edge not in resources:resources[edge]=len(resources)
                edges.append(resources[edge]);values.append(value)
            offsets.append(len(edges))
    rows=(c.c_int*(k*n))(*(-1 if v is None else v for row in cover for v in row))
    off=(c.c_int*len(offsets))(*offsets)
    es=(c.c_int*max(1,len(edges)))(*edges)
    ws=(c.c_double*max(1,len(values)))(*values)
    create=library.capacity_create
    create.argtypes=[c.c_int,c.c_int,c.c_int,c.POINTER(c.c_int),c.POINTER(c.c_int),
                     c.POINTER(c.c_int),c.POINTER(c.c_double)]
    create.restype=c.c_void_p
    destroy=library.capacity_destroy;destroy.argtypes=[c.c_void_p];destroy.restype=None
    run=library.capacity_evaluate
    run.argtypes=[c.c_void_p,c.c_int,c.c_int,c.POINTER(c.c_ubyte)];run.restype=c.c_double
    context=create(n,k,len(resources),rows,off,es,ws)
    if not context:raise MemoryError('capacity context allocation failed')

    def evaluate(a,b,cycle):
        if not cleanup.alive:raise ValueError('capacity evaluator is closed')
        cycle=tuple(cycle)
        if (type(a) is not int or type(b) is not int or not 0<=a<k or not 0<=b<k
            or any(type(s) is not int or not 0<=s<n for s in cycle)):
            raise ValueError('invalid capacity exchange')
        mask=(c.c_ubyte*n)()
        for s in cycle:mask[s]=1
        return run(context,a,b,mask)
    cleanup=weakref.finalize(evaluate,destroy,context)
    evaluate.close=cleanup
    return evaluate
