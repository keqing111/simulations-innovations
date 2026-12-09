// Invoke the existing original-host exporter, adding read-only provenance checks.
// No alternative matching, stage order, balancing, or dispatch implementation.
#include "fast_alltoall/alltoall_local_scheduler.h"
#include "fast_alltoall/alltoall_algorithm.h"
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

static std::vector<uint64_t> reconstructed;
static int ranks;

static void audited_restore(LocalScheduler* local, uint dst_server,
    uint64_t (*channel)[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER_SQUARE],
    uint64_t (*sizes)[MAX_GPU_PER_SERVER],
    recv_data_t (*restore)[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER_SQUARE],
    uint64_t (*dispatch)[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER],
    recv_data_t (*direct)[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER_SQUARE], uint64_t quota) {
  restore_one_server(local, dst_server, channel, sizes, restore, dispatch, direct, quota);
  if (dst_server == local->server_id) return;
  const uint g = local->gpu_n;
  for (uint lane = 0; lane < g; ++lane) {
    uint64_t total = 0;
    for (uint d = 0; d < g; ++d) {
      uint64_t dispatched = 0;
      for (uint original_src = 0; original_src < g; ++original_src) {
        const uint64_t amount = (*channel)[lane][d*g+original_src];
        reconstructed[(local->server_id*g+original_src)*ranks+dst_server*g+d] += amount;
        total += amount; dispatched += amount;
      }
      if (dispatched != (*dispatch)[lane][d])
        throw std::runtime_error("FAST channel/dispatch conservation failed");
    }
    if (total != (*sizes)[lane] || total > quota)
      throw std::runtime_error("FAST channel/quota conservation failed");
  }
}

static void flow(int src, int dst, uint64_t bytes, const char* phase, int stage) {
  if (bytes && src != dst)
    std::cout << "F " << src << ' ' << dst << ' ' << bytes << ' ' << phase << ' ' << stage << '\n';
}

// Same native-only call sequence and output order as native_host_dump.cc.
// This driver contains no alternative matching/balancing implementation.
static void run_native(std::vector<uint64_t>& data, int n, int g) {
  std::vector<LocalScheduler> locals(n);
  Matrix server;
  init_matrix(&server, n);
  for (int s = 0; s < n; ++s) {
    init_local_scheduler(&locals[s], data.data()+s*g*n*g, g, n, s);
    for (int d = 0; d < n; ++d) set_matrix(&server, locals[s].server2server_data[d], s, d);
  }
  FastAll2All ata;
  init_fastall2all(&ata, &server);
  to_scaled_doubly_stochastic_matrix_fastall2all(&ata);
  decompose_fastall2all(&ata);
  for (int s = 0; s < n; ++s) for (int d = 0; d < n; ++d) if (s != d) {
    balance_data_t balance[MAX_GPU_PER_SERVER_SQUARE] = {};
    balance_one_server(&locals[s], d, &balance);
    for (int a = 0; a < g; ++a) for (int b = 0; b < g; ++b) {
      uint64_t bytes = 0;
      for (int z = 0; z < g; ++z) bytes += balance[a*g+b].sz[z];
      flow(s*g+a, s*g+b, bytes, "balance", d);
    }
  }
  for (int s = 0; s < n; ++s) for (int a = 0; a < g; ++a) for (int b = 0; b < g; ++b)
    flow(s*g+a, s*g+b, locals[s].intrinsic_all2all[a*g+b], "intrinsic", 0);
  for (uint k = 0; k < ata.p_sets_n; ++k) {
    auto& p = ata.p_sets[ata.p_sets_ascending[ata.p_sets_n-1-k]];
    std::cout << "P " << k << ' ' << p.frequency;
    for (int s = 0; s < n; ++s) { uint d; map_lookup(p.mp, p.mp_n, s, &d); std::cout << ' ' << d; }
    std::cout << '\n';
    for (int s = 0; s < n; ++s) {
      uint d; map_lookup(p.mp, p.mp_n, s, &d);
      uint64_t channel[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER_SQUARE] = {}, sizes[MAX_GPU_PER_SERVER] = {};
      recv_data_t restore[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER_SQUARE] = {}, direct[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER_SQUARE] = {};
      uint64_t dispatch[MAX_GPU_PER_SERVER][MAX_GPU_PER_SERVER] = {};
      audited_restore(&locals[s], d, &channel, &sizes, &restore, &dispatch, &direct, p.frequency);
      for (int a = 0; a < g; ++a) {
        flow(s*g+a, d*g+a, sizes[a], "inter", k);
        if (s != int(d)) for (int b = 0; b < g; ++b) flow(d*g+a, d*g+b, dispatch[a][b], "dispatch", k);
      }
    }
  }
  for (auto& local : locals) free_local_scheduler(&local);
  free_fastall2all(&ata); free_matrix(&server);
}

int main(int argc, char** argv) {
  try {
    if (argc != 5 || std::string(argv[3]) != "native")
      throw std::runtime_error("audited exporter accepts native strategy only");
    const int servers = std::stoi(argv[1]), gpus = std::stoi(argv[2]);
    if (servers < 1 || servers > MAX_SERVER_NUM || gpus < 1 || gpus > MAX_GPU_PER_SERVER)
      throw std::runtime_error("invalid FAST dimensions");
    ranks = servers*gpus;
    std::ifstream input(argv[4]);
    std::vector<uint64_t> demand(ranks*ranks);
    for (auto& value : demand) {
      if (!(input >> value) || value > UINT32_MAX)
        throw std::runtime_error("invalid FAST demand or unsupported integer range");
    }
    std::string extra;
    if (input >> extra) throw std::runtime_error("trailing matrix values");
    // The original frequency return type is uint32_t. Check a conservative
    // bound before entering the original decomposition rather than changing it.
    std::vector<uint64_t> rows(servers, 0), cols(servers, 0);
    for (int s = 0; s < servers; ++s) for (int d = 0; d < servers; ++d) if (s != d) {
      uint64_t bytes = 0;
      for (int a = 0; a < gpus; ++a) for (int b = 0; b < gpus; ++b)
        bytes += demand[(s*gpus+a)*ranks+d*gpus+b];
      rows[s] += (bytes+gpus-1)/gpus; cols[d] += (bytes+gpus-1)/gpus;
    }
    for (int s = 0; s < servers; ++s)
      if (rows[s] > UINT32_MAX || cols[s] > UINT32_MAX)
        throw std::runtime_error("original FAST frequency sum exceeds uint32_t");
    reconstructed.assign(ranks*ranks, 0);
    run_native(demand, servers, gpus);
    uint64_t remote_bytes = 0;
    for (int s = 0; s < ranks; ++s) for (int d = 0; d < ranks; ++d) if (s/gpus != d/gpus) {
      if (reconstructed[s*ranks+d] != demand[s*ranks+d])
        throw std::runtime_error("FAST lost or duplicated original GPU-pair payload");
      remote_bytes += reconstructed[s*ranks+d];
    }
    std::cerr << "FAST_PROVENANCE_OK " << remote_bytes << '\n';
    return 0;
  } catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
