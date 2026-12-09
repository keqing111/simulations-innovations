// Isolated actual-ns3 queue test, not a network performance experiment.
#include "ns3/broadcom-egress-queue.h"
#include <cstring>
#include <iostream>
#include <new>
int main(){
  void* storage=::operator new(sizeof(ns3::BEgressQueue));
  std::memset(storage,0xff,sizeof(ns3::BEgressQueue));
  auto q=ns3::CompleteConstruct(new(storage) ns3::BEgressQueue);
  bool paused[ns3::BEgressQueue::qCnt]={};
  for(unsigned size:{1u,8u,64u,9000u}){
    if(!q->Enqueue(ns3::Create<ns3::Packet>(size),3))return 2;
    auto p=q->DequeueRR(paused);
    if(!p||p->GetSize()!=size||q->GetNBytesTotal()!=0)return 3;
  }
  q=nullptr;
  std::cout<<"poisoned-storage queue round trips passed\n";
}
