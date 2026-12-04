# Local qualification timings

All timings are in seconds.

| Invocation | Reward | Generation | Namespace startup | Candidate execution | Scoring | Lifecycle | Cleanup | Total |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Reference, four CPUs | 1.0 | 17.349 | 0.023 | 307.052 | 77.712 | 51.233 | 0.058 | 455.779 |
| Reference repeat, four CPUs | 1.0 | 19.359 | 0.023 | 310.514 | 83.295 | 67.139 | 0.135 | 482.785 |
| No-op, four CPUs | 0.0 | 44.167 | 0.024 | 20.263 | Skipped | Skipped | 0.225 | 65.598 |
| Reference, two CPUs | 1.0 | 72.401 | 0.024 | 304.068 | 92.064 | 53.247 | 0.082 | 523.807 |
| No-op, two CPUs | 0.0 | 39.714 | 0.025 | 37.870 | Skipped | Skipped | 0.105 | 78.491 |

The total includes input verification, candidate staging, and output recording.
Cleanup measures removal of the outer verifier workspace. Lifecycle fixture cleanup is included in the lifecycle phase.
