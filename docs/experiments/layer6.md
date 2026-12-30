# Layer 6 matched incident diagnosis

**Keep deterministic rules as the default.** Rules, one agent and three agents each matched all six expected incident diagnoses. The multi-agent Flow provided no measured accuracy or grounding gain on these fixtures and consumed more time, tool calls and memory. Both CrewAI strategies remain available for further comparison.

## Measured comparison

The benchmark used the same opening evidence for schema violations, missing values with concurrent feature shift, feature drift, station-level error increase, insufficient labels and stale observations. Each method ran in a fresh CLI process against the same read-only MCP implementation. Before scoring, the native probe executed an MCP tool call and produced an evidence-supported Pydantic response.

| Method | Correct | Unsupported proposals | Median latency | MCP calls per incident | Peak client and MCP RSS | Median client CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic rules | 6/6 | 0 | 2.14 s | 1 | 486 MiB | 2.34 s |
| Single Incident Commander | 6/6 | 0 | 25.64 s | 2 | 656 MiB | 7.80 s |
| Three-role Flow | 6/6 | 0 | 42.39 s | 7 | 656 MiB | 10.15 s |

The strategies made 6, 12 and 42 actual MCP calls across the six incidents. Unsupported proposals are proposals rejected by the evidence or action gate. Rejected tool requests and malformed structured outputs are tracked separately. This run recorded none of either type. The table measures wall time inside the investigation, including MCP startup and teardown. CPU seconds sum the client and reaped MCP subprocess usage. Peak RSS sums sampled resident pages in that process tree, so shared pages can be counted more than once.

The Apple M4 had 16 GB unified memory. Ollama 0.33.3 used the installed Qwen3.5 4B Q4_K_M with digest `2a654d98e6fba55d452b7043684e9b57a947e393bbffa62485a7aac05ee4eefd`. The compatibility probe used a 4,096-token context. Ollama reported **3,144,910,109 resident model bytes** for the agent strategies, separate from the client RSS. The rules strategy made no requests to Ollama. [Raw per-case measurements and reports](layer6-results.json)

## Interpretation and reproduction

The expected label is the known injected symptom, and the final diagnosis must cite the incident's opening signal. These controlled cases exercise tool and evidence handling. They do not estimate accuracy on ambiguous operational incidents or show that the agents can discover an underlying production root cause. Model memory and latency will vary with context, hardware and load.

```sh
uv run --locked aerosentinel investigate benchmark
```

Use the [runbook](../runbooks/0007-incident-investigation.md) to start Ollama, match the model digest and run the live probe. The transient CrewAI workflows cannot grant authorization. Every published result is advisory.
