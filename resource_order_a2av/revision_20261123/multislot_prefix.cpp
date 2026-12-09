// Exact prefix reuse for pooled FIFO endpoint slots. No sharing/CC model.
// Every source and destination has C reusable slots; starts stay FIFO even
// when completions arrive out of order. Compile separately from frozen libs.
#include <algorithm>
#include <cmath>
#include <limits>
#include <vector>

namespace {
struct State {
  std::vector<double> send,recv,last_send,last_credit;
  double maximum=0.;int observations=0;
  State(int n,int slots):send(n*slots),recv(n*slots),last_send(n),last_credit(n){}
};
struct Context {
  int n,k,c;
  std::vector<int> cover;
  std::vector<double> costs,records;
  std::vector<State> prefixes;
  Context(int size,int groups,int slots,const int* rows,const double* times)
      :n(size),k(groups),c(slots),cover(rows,rows+size*groups),costs(times,times+4*size*size){
    prefixes.reserve(k+1);prefixes.emplace_back(n,c);
    for(int stage=0;stage<k;++stage){
      prefixes.push_back(prefixes.back());auto& s=prefixes.back();
      for(int src=0;src<n;++src){
        double old=s.maximum;
        if(step(s,src,cover[stage*n+src])&&(records.empty()||s.maximum>old))records.push_back(s.maximum);
      }
    }
  }
  bool step(State& s,int src,int dst)const{
    if(dst<0)return false;
    const double* cost=costs.data()+4*(src*n+dst);
    if(cost[2]<0.)return false;
    auto tx=std::min_element(s.send.begin()+src*c,s.send.begin()+(src+1)*c);
    auto rx=std::min_element(s.recv.begin()+dst*c,s.recv.begin()+(dst+1)*c);
    const double grant=std::max(s.last_credit[dst],*rx);
    const double start=std::max(std::max(s.last_send[src],*tx),grant+cost[1]);
    const double done=start+cost[0]+cost[2];
    *rx=done;*tx=done+cost[3];s.last_credit[dst]=grant;s.last_send[src]=start;
    s.maximum=std::max(s.maximum,done);++s.observations;
    return true;
  }
  double first_crossing(double cutoff)const{
    auto hit=std::lower_bound(records.begin(),records.end(),cutoff);
    return hit==records.end()?prefixes.back().maximum:*hit;
  }
};
}

extern "C" int multislot_prefix_abi(){return 2;}
extern "C" void* multislot_prefix_create(int n,int groups,int slots,const int* cover,const double* costs){
  if(n<=0||groups<=0||slots<=0||!cover||!costs)return nullptr;
  try{return new Context(n,groups,slots,cover,costs);}catch(...){return nullptr;}
}
extern "C" void multislot_prefix_destroy(void* pointer){delete static_cast<Context*>(pointer);}
extern "C" double multislot_prefix_original(void* pointer){
  const auto* ctx=static_cast<const Context*>(pointer);
  return ctx?ctx->prefixes.back().maximum:std::numeric_limits<double>::quiet_NaN();
}
extern "C" double multislot_prefix_evaluate(void* pointer,int a,int b,const unsigned char* mask,double cutoff){
  const auto* ctx=static_cast<const Context*>(pointer);
  if(!ctx||a<0||b<0||a>=ctx->k||b>=ctx->k||!mask||std::isnan(cutoff))
    return std::numeric_limits<double>::quiet_NaN();
  const int first=std::min(a,b);
  State state=ctx->prefixes[first];
  if(state.observations&&state.maximum>=cutoff)return ctx->first_crossing(cutoff);
  for(int stage=first;stage<ctx->k;++stage)for(int src=0;src<ctx->n;++src){
    int row=stage;
    if(mask[src]){if(stage==a)row=b;else if(stage==b)row=a;}
    if(ctx->step(state,src,ctx->cover[row*ctx->n+src])&&state.maximum>=cutoff)return state.maximum;
  }
  return state.maximum;
}
