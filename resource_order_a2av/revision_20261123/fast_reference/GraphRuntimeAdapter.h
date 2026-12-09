#ifndef RESOURCE_ORDER_GRAPH_RUNTIME_ADAPTER_H
#define RESOURCE_ORDER_GRAPH_RUNTIME_ADAPTER_H

// Isolated replacement of the existing backend callback ABI. The historical
// runtime is used only for input validation, never for timing or scheduling.
#define NativeFastRuntime HistoricalSingleSlotRuntime
#include "HistoricalNativeFastRuntime.h"
#undef NativeFastRuntime
#include "PacketDagRuntime.h"
#include <cstdlib>
#include <fstream>
#include <memory>

class NativeFastRuntime {
 public:
  using SendCredit=HistoricalSingleSlotRuntime::SendCredit;
  using Trace=HistoricalSingleSlotRuntime::Trace;
  using Timer=HistoricalSingleSlotRuntime::Timer;
  NativeFastRuntime(int ranks,int stages,const std::vector<NativeFastCommand>& commands,
      SendCredit credit,Trace trace,bool barrier=false,
      NativeFastLocalTimes local={},Timer timer={},bool rounds=false){
    if(barrier||rounds||local.gpus)throw std::runtime_error("DAG mode forbids barriers/local timers");
    HistoricalSingleSlotRuntime validate(ranks,stages,commands,credit,trace,false,local,timer,false);
    const char* path=std::getenv("SIMAI_PACKET_DAG_FILE");
    if(!path||!*path)throw std::runtime_error("missing SIMAI_PACKET_DAG_FILE");
    std::ifstream input(path);auto spec=read_packet_dag(input);
    if(spec.ranks!=ranks)throw std::runtime_error("DAG and transport rank counts differ");
    std::map<int,int> src,dst;
    for(auto c:commands){if(c.send>=0)src[c.send]=c.rank;if(c.recv>=0)dst[c.recv]=c.rank;}
    if(src.size()!=spec.flows.size()||dst.size()!=spec.flows.size())
      throw std::runtime_error("DAG and packet flow counts differ");
    for(auto f:spec.flows)if(!src.count(f.id)||!dst.count(f.id)||src.at(f.id)!=f.src||dst.at(f.id)!=f.dst)
      throw std::runtime_error("DAG and packet endpoints differ");
    impl_.reset(new PacketDagRuntime(ranks,spec.gpus,spec.remote_slots,spec.local_slots,
                                   spec.flows,spec.nodes,credit,trace,spec.split));
  }
  void start(){impl_->start();}
  void enqueue(int id,std::function<void()> release){impl_->enqueue(id,release);}
  void credit_arrived(int id){impl_->credit_arrived(id);}
  void received(int id){impl_->received(id);}
  void acknowledged(int id){impl_->acknowledged(id);}
  bool finished()const{return impl_->finished();}
 private:
  std::unique_ptr<PacketDagRuntime> impl_;
};
#endif
