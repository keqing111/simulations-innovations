// Deterministic callback-contract test. Durations are arbitrary test fixtures,
// not a network model and never reported as experimental performance.
#ifdef DAG_REFERENCE_HEADER
#include DAG_REFERENCE_HEADER
#else
#include "PacketDagRuntime.h"
#endif
#include <fstream>
#include <iostream>
#include <memory>
#include <queue>
#include <tuple>
#ifdef CHECK_FROZEN_FIFO
#include "NativeFastRuntime.h"
#include <sstream>
#include <cstdlib>
#endif

int main(int argc,char** argv){
  try{
#ifdef CHECK_FROZEN_FIFO
    if(argc!=3)throw std::runtime_error("expected graph and original command paths");
#else
    if(argc!=2&&!(argc==3&&(std::string(argv[2])=="--registration-only"||
                            std::string(argv[2])=="--synchronous")))
      throw std::runtime_error("expected graph fixture path");
#endif
    std::ifstream input(argv[1]);auto spec=read_packet_dag(input);
    using Work=std::tuple<long long,int,int,int>; // time,stable sequence,kind,flow
    std::priority_queue<Work,std::vector<Work>,std::greater<Work>> pending;
    long long now=0;int seq=0;
    const bool synchronous=argc==3&&std::string(argv[2])=="--synchronous";
#ifdef CHECK_FROZEN_FIFO
    std::unique_ptr<NativeFastRuntime> runtime;
#else
    std::unique_ptr<PacketDagRuntime> runtime;
#endif
    auto trace=[&](const char* kind,int flow,int rank,int stage){
      std::cout<<now<<','<<kind<<','<<flow<<','<<rank<<','<<stage<<'\n';
#ifndef CHECK_FROZEN_FIFO
      if(runtime)for(int r=0;r<spec.ranks;++r)for(int p=0;p<2;++p){
        int cap=p?spec.remote_slots:spec.local_slots;
        if(runtime->active_send(r,p)>cap||runtime->active_receive(r,p)>cap)
          throw std::runtime_error("slot cap exceeded");
      }
#endif
    };
#ifdef CHECK_FROZEN_FIFO
    if(spec.split)throw std::runtime_error("frozen FIFO comparison requires shared pool");
    std::ifstream commands_file(argv[2]);std::string line;
    if(!std::getline(commands_file,line))throw std::runtime_error("missing commands");
    for(auto& c:line)if(c==',')c=' ';
    std::istringstream header(line);int ranks,stages,barrier,rounds;
    if(!(header>>ranks>>stages>>barrier>>rounds)||ranks!=spec.ranks||barrier||rounds)
      throw std::runtime_error("invalid FIFO command header");
    std::vector<NativeFastCommand> commands;
    while(std::getline(commands_file,line)){
      for(auto& c:line)if(c==',')c=' ';
      std::istringstream row(line);NativeFastCommand c;
      if(!(row>>c.rank>>c.stage>>c.send>>c.recv>>c.peer))throw std::runtime_error("invalid FIFO command");
      commands.push_back(c);
    }
    std::string slots=std::to_string(spec.remote_slots);
    setenv("SIMAI_RESOURCE_ORDER_CONCURRENCY",slots.c_str(),1);
    runtime.reset(new NativeFastRuntime(ranks,stages,commands,[&](int id,int,int){
      if(id>=0)pending.emplace(now+3,seq++,2,id);
    },trace));
#else
    runtime.reset(new PacketDagRuntime(spec.ranks,spec.gpus,spec.remote_slots,spec.local_slots,
        spec.flows,spec.nodes,[&](int id,int,int){
          if(synchronous)runtime->credit_arrived(id);
          else pending.emplace(now+3,seq++,2,id);
        },trace,spec.split));
#endif
    runtime->start();
    for(auto f:spec.flows)runtime->enqueue(f.id,[&,f](){
      if(synchronous){runtime->received(f.id);runtime->acknowledged(f.id);}
      else pending.emplace(now+5+(f.id%5)*7,seq++,4,f.id);
    });
#ifndef CHECK_FROZEN_FIFO
    if(argc==3&&std::string(argv[2])=="--registration-only"){
      std::cout<<"registered,"<<spec.flows.size()<<'\n';return 0;
    }
#endif
    size_t callbacks=0;
    while(!pending.empty()){
      auto w=pending.top();pending.pop();now=std::get<0>(w);
      int kind=std::get<2>(w),id=std::get<3>(w);
      if(kind==2)runtime->credit_arrived(id);
      else if(kind==4){runtime->received(id);pending.emplace(now+2,seq++,5,id);}
      else runtime->acknowledged(id);
      if(++callbacks>spec.flows.size()*3)throw std::runtime_error("duplicate callback");
    }
    if(!runtime->finished())throw std::runtime_error("unfinished DAG or capacity deadlock");
#ifndef CHECK_FROZEN_FIFO
    for(auto f:spec.flows)for(bool remote:{false,true})
      if(runtime->active_send(f.src,remote)||runtime->active_receive(f.dst,remote))
        throw std::runtime_error("slots leaked");
#endif
    if(!spec.flows.empty()){
      bool rejected=false;
      try{runtime->acknowledged(spec.flows[0].id);}catch(const std::runtime_error&){rejected=true;}
      if(!rejected)throw std::runtime_error("duplicate ACK accepted");
    }
    return 0;
  }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
