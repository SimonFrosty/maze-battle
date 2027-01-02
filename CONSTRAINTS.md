# Constraints

Last reviewed: 2026-12-31 by @SimonFrosty

## Floor (always enforced, no setup required)

- No new suppression comments without an exception: `# noqa`, `# type: ignore`, `@ts-ignore`, `eslint-disable`
- No unimplemented stubs: `raise NotImplementedError`, `throw new Error("Not implemented")`, empty `catch {}`
- No skipped or deleted tests without a documented reason in the commit message
- No secrets, tokens, or API keys in source
- No unguarded Pygame color/alpha values outside `0..255`
- This file does not get weakened to make a change pass

## Enforced with numbers

| Dimension | Rule | Checked by | Runs at |
|-----------|------|-----------|---------|
| Python Tests | 0 failures (100% pass, ≥ 196 tests) | `D:\antigravity\shared_env\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` | task end |
| Worker Tests | 0 failures (100% pass, ≥ 13 tests) | `D:\antigravity\tools\node\node.exe --test workers/relay/test/*.test.mjs` | task end |
| Broadcast Rate | Host `STATE_UPDATE` coalesced ≤ 30 Hz (≥ 33ms interval) | `tests/test_net_latency.py` | task end |
| Payload Size | Normal `STATE_UPDATE` JSON ≤ 12 KB (cached pulse deltas) | `tests/test_net_latency.py` | task end |
| Prediction Safety | 0 snap-backs / desyncs under simulated 180 ms RTT + jitter | `tests/test_net_latency.py` | task end |
| Local Check Budget | Full local test suite completes in ≤ 30s | wall-clock duration of test commands above | task end |
| Security: Relay | Origin allowlist + host-secret auth + capacity/size/rate caps enforced | `workers/relay/test/*.test.mjs` + `python D:\antigravity\tools\security_scan.py .` | task end, pre-push |
| Optional P2P Safety | Missing `aiortc` or blocked UDP silently falls back to `MB2-` WS (0 crashes) | `tests/test_net_latency.py` | task end |

## Measured, not yet enforced (Ratchets)

| Metric | Today (v1.4.8) | Direction |
|--------|----------------|-----------|
| Total automated tests | 265 (248 Python + 17 Worker) | must not fall |
| Local WS relay median RTT | 107 ms (P2P LAN <2 ms) | must not rise |
| Guest perceived move latency | ~0 ms (client-owned `MOVE_POS` + sub-tile glide) | must stay ~0 ms |

## Exceptions

| ID | Rule | Path | Reason | Owner | Expires |
|----|------|------|--------|-------|---------|
| — | None active | — | — | — | — |
