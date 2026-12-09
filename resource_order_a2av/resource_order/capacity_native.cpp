// Full capacity-proxy replay in exactly the Python source/group order.
// Standalone prototype: not loaded by the frozen study or its optimizers.
#include <algorithm>
#include <cmath>
#include <limits>
#include <vector>

namespace {
struct Capacity {
  int n, groups, resources;
  std::vector<int> rows, offsets, edges;
  std::vector<double> work;
  Capacity(int n_, int k, int m, const int* r, const int* o,
           const int* e, const double* w)
      : n(n_), groups(k), resources(m), rows(r,r+n_*k),
        offsets(o,o+n_*n_+1), edges(e,e+o[n_*n_]), work(w,w+o[n_*n_]) {}
};
}

extern "C" void* capacity_create(int n, int k, int m, const int* rows,
                                 const int* offsets, const int* edges,
                                 const double* work) {
  if (n<=0 || k<=0 || m<0 || !rows || !offsets || !edges || !work) return nullptr;
  try { return new Capacity(n,k,m,rows,offsets,edges,work); }
  catch (...) { return nullptr; }
}

extern "C" void capacity_destroy(void* p) { delete static_cast<Capacity*>(p); }

extern "C" double capacity_evaluate(void* p, int a, int b, const unsigned char* mask) {
  const auto* c=static_cast<const Capacity*>(p);
  if (!c || a<0 || b<0 || a>=c->groups || b>=c->groups || !mask)
    return std::numeric_limits<double>::quiet_NaN();
  std::vector<double> loads(c->resources);
  double total=0.;
  for (int k=0;k<c->groups;++k) {
    std::fill(loads.begin(),loads.end(),0.);
    for (int src=0;src<c->n;++src) {
      int row=k;
      if (mask[src]) {
        if (k==a) row=b;
        else if (k==b) row=a;
      }
      const int dst=c->rows[row*c->n+src];
      if (dst<0) continue;
      const int pair=src*c->n+dst;
      for (int t=c->offsets[pair];t<c->offsets[pair+1];++t)
        loads[c->edges[t]]+=c->work[t];
    }
    double maximum=0.;
    for (double value:loads) maximum=std::max(maximum,value);
    total+=maximum;
  }
  return total;
}
