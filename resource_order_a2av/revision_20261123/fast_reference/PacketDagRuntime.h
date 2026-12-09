#ifndef RESOURCE_ORDER_PACKET_DAG_RUNTIME_H
#define RESOURCE_ORDER_PACKET_DAG_RUNTIME_H

// Packet-event execution of explicit precedences. No durations, barriers,
// bandwidth multipliers or synthetic completion timers are introduced here.
// Local and remote transfers use separate bounded slot pools at each GPU;
// they still compete on the same physical links in the network backend.
#include <array>
#include <algorithm>
#include <functional>
#include <istream>
#include <map>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

struct PacketDagFlow { int id,src,dst,stage; };
// 0=gate, 1=credit_send, 2=credit_arrive, 3=data_release,
// 4=data_ready, 5=ack_done. Vector positions are stable node IDs.
struct PacketDagNode { int kind,flow; std::vector<int> after; };

struct PacketDagSpec {
  int ranks,gpus,remote_slots,local_slots;
  bool split;
  std::vector<PacketDagFlow> flows;
  std::vector<PacketDagNode> nodes;
};

inline PacketDagSpec read_packet_dag(std::istream& input){
  std::string version,pools;PacketDagSpec spec;int nf,nn;
  if(!(input>>version>>spec.ranks>>spec.gpus>>spec.remote_slots>>spec.local_slots>>pools>>nf>>nn)||
     version!="packet-dag-v1"||(pools!="split"&&pools!="shared")||
     nf<0||nn<0||nf>10000000||nn>100000000)
    throw std::runtime_error("invalid packet DAG header");
  spec.split=pools=="split";
  for(int i=0;i<nf;++i){
    PacketDagFlow flow;
    if(!(input>>flow.id>>flow.src>>flow.dst>>flow.stage))throw std::runtime_error("truncated DAG flow");
    spec.flows.push_back(flow);
  }
  for(int i=0;i<nn;++i){
    PacketDagNode node;int id,count;
    if(!(input>>id>>node.kind>>node.flow>>count)||id!=i||count<0||count>nn)
      throw std::runtime_error("invalid DAG node record");
    for(int j=0;j<count;++j){
      int parent;if(!(input>>parent))throw std::runtime_error("truncated DAG edge");
      node.after.push_back(parent);
    }
    spec.nodes.push_back(node);
  }
  std::string extra;if(input>>extra)throw std::runtime_error("trailing DAG records");
  return spec;
}

class PacketDagRuntime {
 public:
  using SendCredit=std::function<void(int,int,int)>;
  using Trace=std::function<void(const char*,int,int,int)>;
  PacketDagRuntime(int ranks,int gpus,int remote_slots,int local_slots,
      const std::vector<PacketDagFlow>& flows,const std::vector<PacketDagNode>& nodes,
      SendCredit credit,Trace trace,bool split=true)
      : n_(ranks),g_(gpus),caps_{{local_slots,remote_slots}},nodes_(nodes),
        credit_(credit),trace_(trace),left_(nodes.size()),next_(nodes.size()),
        done_(nodes.size()),sending_(ranks),receiving_(ranks),ready_version_(nodes.size()),
        credits_(2*ranks),releases_(2*ranks),split_(split) {
    if(n_<=0||g_<=0||n_%g_||local_slots<=0||remote_slots<=0)
      throw std::runtime_error("invalid DAG capacity dimensions");
    for(auto f:flows){
      if(f.id<0||f.src<0||f.src>=n_||f.dst<0||f.dst>=n_||f.src==f.dst||
         !flows_.emplace(f.id,f).second)throw std::runtime_error("invalid DAG flow");
      events_[f.id]={{-1,-1,-1,-1,-1,-1}};
    }
    for(size_t i=0;i<nodes.size();++i){
      const auto& node=nodes[i];
      if(node.kind<0||node.kind>5||(node.kind==0&&node.flow!=-1))
        throw std::runtime_error("invalid DAG node kind");
      if(node.kind){
        if(!flows_.count(node.flow)||events_.at(node.flow)[node.kind]>=0)
          throw std::runtime_error("unknown/duplicate DAG flow event");
        events_.at(node.flow)[node.kind]=int(i);
      }
      std::set<int> unique;
      for(int parent:node.after){
        if(parent<0||parent>=int(nodes.size())||!unique.insert(parent).second)
          throw std::runtime_error("invalid DAG dependency");
        next_[parent].push_back(int(i));
      }
      left_[i]=int(node.after.size());
      if(!left_[i])ready_.insert(int(i));
    }
    for(const auto& item:events_)for(int k=1;k<=5;++k){
      int node=item.second[k];
      if(node<0)throw std::runtime_error("missing DAG flow event");
      if(k>1){
        const auto& parents=nodes_[node].after;
        if(std::set<int>(parents.begin(),parents.end()).count(item.second[k-1])!=1)
          throw std::runtime_error("missing DAG causal event chain");
      }
    }
    auto degree=left_;auto todo=ready_;size_t visited=0;
    while(!todo.empty()){
      int id=*todo.begin();todo.erase(todo.begin());++visited;
      for(int child:next_[id])if(--degree[child]==0)todo.insert(child);
    }
    if(visited!=nodes_.size())throw std::runtime_error("cyclic packet DAG");
    for(int id:ready_)index_ready(id);
  }
  void start(){if(!begun_){begun_=true;trace_("begin",-1,-1,-1);pump();}}
  void enqueue(int id,std::function<void()> callback){
    if(!flows_.count(id)||!callbacks_.emplace(id,callback).second)
      throw std::runtime_error("unknown/duplicate DAG payload registration");
    // Registration changes only this flow's release eligibility. Scanning all
    // ready credits when that release still awaits its credit/parents adds
    // O(number_of_flows * ready_credits) host work at the same simulated time.
    // The eventual predecessor callback will pump when this release is ready.
    const int node=events_.at(id)[3];
    const auto f=flows_.at(id);
    if(!left_[node]&&!done_[node])index_ready(node);
    ++wake_version_;
    if(!left_[node]&&!done_[node]&&sending_[f.src][plane(f)]<caps_[plane(f)])pump();
  }
  void credit_arrived(int id){external(id,2);}
  void received(int id){external(id,4);}
  void acknowledged(int id){external(id,5);}
  bool finished()const{return begun_&&completed_==nodes_.size();}
  int active_send(int rank,bool remote)const{return sending_.at(rank)[remote?1:0];}
  int active_receive(int rank,bool remote)const{return receiving_.at(rank)[remote?1:0];}
 private:
  int plane(const PacketDagFlow& f)const{return split_&&f.src/g_==f.dst/g_?0:1;}
  void index_ready(int id){
    const auto& node=nodes_[id];
    if(node.kind==0){gates_.insert(id);return;}
    if(node.kind!=1&&node.kind!=3)return;
    const auto f=flows_.at(node.flow);const int p=plane(f);
    if(node.kind==1)credits_[2*f.dst+p].insert(id);
    else if(callbacks_.count(f.id))releases_[2*f.src+p].insert(id);
  }
  void unindex(int id){
    const auto& node=nodes_[id];
    if(node.kind==0){gates_.erase(id);return;}
    if(node.kind!=1&&node.kind!=3)return;
    const auto f=flows_.at(node.flow);const int p=plane(f);
    if(node.kind==1)credits_[2*f.dst+p].erase(id);
    else releases_[2*f.src+p].erase(id);
  }
  std::vector<int> candidates(size_t version,int after)const{
    std::vector<int> result;
    auto append=[&](const std::set<int>& pool,int count){
      for(auto it=pool.upper_bound(after);it!=pool.end()&&count>0;++it){
        if(ready_version_[*it]<=version){result.push_back(*it);--count;}
      }
    };
    append(gates_,int(gates_.size()));
    for(int rank=0;rank<n_;++rank)for(int p=0;p<2;++p){
      append(credits_[2*rank+p],caps_[p]-receiving_[rank][p]);
      append(releases_[2*rank+p],caps_[p]-sending_[rank][p]);
    }
    std::sort(result.begin(),result.end());
    return result;
  }
  void complete(int id){
    if(done_[id]||left_[id])throw std::runtime_error("premature/duplicate DAG completion");
    done_[id]=true;ready_.erase(id);unindex(id);++completed_;
    for(int child:next_[id])if(--left_[child]==0){
      ready_.insert(child);ready_version_[child]=++ready_epoch_;index_ready(child);
    }
  }
  void external(int flow,int kind){
    if(!begun_||!events_.count(flow))throw std::runtime_error("unexpected DAG callback");
    int id=events_.at(flow)[kind];
    if(done_[id]||left_[id])throw std::runtime_error("premature/duplicate DAG callback");
    const auto f=flows_.at(flow);int p=plane(f);
    if(kind==4&&--receiving_[f.dst][p]<0)throw std::runtime_error("DAG receive underflow");
    if(kind==5&&--sending_[f.src][p]<0)throw std::runtime_error("DAG send underflow");
    ++wake_version_;
    complete(id);
    trace_(kind==2?"credit_arrive":kind==4?"data_ready":"ack_done",
           flow,kind==4?f.dst:f.src,f.stage);
    pump();
  }
  void pump(){
    if(!begun_||pumping_)return;
    pumping_=true;
    bool progress=true;
    while(progress){
      progress=false;
      // Equivalent to the old full ready-set snapshot, but only the first
      // available-slot-count entries of each pool can run without a wakeup.
      // Readiness epochs defer newly-ready nodes to the next pass. A synchronous
      // callback can free slots: rebuild the unvisited suffix of THIS snapshot.
      const size_t version=ready_epoch_;
      auto batch=candidates(version,-1);size_t cursor=0;
      while(cursor<batch.size()){
        const int id=batch[cursor++];
        if(done_[id])continue;
        const auto& node=nodes_[id];const size_t wake=wake_version_;
        if(node.kind==0){complete(id);progress=true;continue;}
        if(node.kind!=1&&node.kind!=3)continue;
        const auto f=flows_.at(node.flow);int p=plane(f);
        if(node.kind==1){
          if(receiving_[f.dst][p]>=caps_[p])continue;
          ++receiving_[f.dst][p];complete(id);progress=true;
          trace_("credit_send",f.id,f.dst,f.stage);credit_(f.id,f.dst,f.src);
        }else{
          if(sending_[f.src][p]>=caps_[p]||!callbacks_.count(f.id))continue;
          ++sending_[f.src][p];complete(id);progress=true;
          trace_("data_release",f.id,f.src,f.stage);callbacks_.at(f.id)();
        }
        if(wake_version_!=wake){batch=candidates(version,id);cursor=0;}
      }
    }
    if(finished()&&!reported_){reported_=true;trace_("finished",-1,-1,-1);}
    pumping_=false;
  }
  int n_,g_;
  std::array<int,2> caps_;
  std::vector<PacketDagNode> nodes_;
  std::map<int,PacketDagFlow> flows_;
  std::map<int,std::array<int,6>> events_;
  SendCredit credit_;Trace trace_;
  std::vector<int> left_;
  std::vector<std::vector<int>> next_;
  std::vector<bool> done_;
  std::vector<std::array<int,2>> sending_,receiving_;
  std::vector<size_t> ready_version_;
  std::vector<std::set<int>> credits_,releases_;
  std::set<int> gates_;
  size_t ready_epoch_=0,wake_version_=0;
  std::set<int> ready_;
  std::map<int,std::function<void()>> callbacks_;
  bool split_,begun_=false,pumping_=false,reported_=false;
  size_t completed_=0;
};
#endif
