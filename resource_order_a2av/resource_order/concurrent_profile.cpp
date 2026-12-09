// Exact acceleration of concurrent_predict.prepare_isolated_profile.
// No congestion model, SIMD approximations, fast-math, or candidate pruning.
#include <algorithm>
#include <cmath>
#include <functional>
#include <queue>
#include <vector>

extern "C" int ro_profile_abi() { return 1; }

extern "C" int ro_isolated_profile(
    int n, int f, int c, int r, int h, const int* endpoints,
    const double* times, const int* offsets, const int* resources,
    const double* work, const int* order, double* out) {
  if (n < 1 || f < 0 || c < 1 || r < 0 || h < 0 || !out ||
      !offsets || offsets[0] != 0 || offsets[f] != h) return -1;
  if (f && (!endpoints || !times || !resources || !work || !order)) return -1;
  using Heap = std::priority_queue<double, std::vector<double>, std::greater<double>>;
  std::vector<Heap> send(n), recv(n);
  std::vector<double> last_send(n, 0.), last_credit(n, 0.), exposure(r, 0.);
  std::vector<bool> used(f, false);
  const int slots = std::min(c, std::max(1, f));
  for (int rank = 0; rank < n; ++rank)
    for (int k = 0; k < slots; ++k) { send[rank].push(0.); recv[rank].push(0.); }
  double maximum = 0.;
  for (int pos = 0; pos < f; ++pos) {
    const int i = order[pos];
    if (i < 0 || i >= f || used[i]) return -2;
    used[i] = true;
    const int src = endpoints[2*i], dst = endpoints[2*i+1];
    if (src < 0 || src >= n || dst < 0 || dst >= n) return -3;
    const double forward = times[3*i], reverse = times[3*i+1], serial = times[3*i+2];
    if (!std::isfinite(forward) || !std::isfinite(reverse) || !std::isfinite(serial) ||
        forward < 0. || reverse < 0. || serial < 0.) return -4;
    const double credit = std::max(last_credit[dst], recv[dst].top()); recv[dst].pop();
    const double start = std::max({last_send[src], send[src].top(), credit+reverse}); send[src].pop();
    const double done = start+serial+forward;
    recv[dst].push(done); send[src].push(done+reverse);
    last_credit[dst] = credit; last_send[src] = start;
    maximum = std::max(maximum, done);
    if (offsets[i] < 0 || offsets[i+1] < offsets[i] || offsets[i+1] > h) return -5;
    for (int j = offsets[i]; j < offsets[i+1]; ++j) {
      if (resources[j] < 0 || resources[j] >= r || !std::isfinite(work[j]) || work[j] < 0.) return -6;
      exposure[resources[j]] += work[j]*start;
    }
  }
  out[0] = maximum;
  out[1] = exposure.empty() ? 0. : *std::max_element(exposure.begin(), exposure.end());
  return std::isfinite(out[0]) && std::isfinite(out[1]) ? 0 : -7;
}
