# Local MCP integration (experimental)

The repository contains one core engine and three entry points: the Agent Skill,
CLI/Python API, and optional MCP adapter. MCP delegates to the existing scripts;
it never executes agent-supplied code or issues final approvals.

## Install and configure

From the checkout, install Python 3.11+ dependencies:

```sh
python -m pip install -r scripts/requirements.txt -r mcp_server/requirements.txt
```

Pass `--project-root` with the absolute path to a dedicated local project data
directory. The launch argument takes precedence over `DWG_REVIEW_ROOT`, which
remains available to older clients. Only permitted relative data paths under that root are
accepted. Do not use your home directory, a whole
drive, or a directory with unrelated secrets. Example MCP client configuration
(adapt absolute paths and syntax to your client):

```json
{
  "mcpServers": {
    "dwg-ai-review": {
      "command": "/absolute/path/to/python",
      "args": ["/absolute/path/to/dwg-ai-review/mcp_server/server.py",
               "--project-root", "/absolute/path/to/approved-drawings"]
    }
  }
}
```

For a stdio launch, the client starts server.py as a subprocess. No remote HTTP
server, credentials or network service is needed. On Windows use your virtual
environment's Scripts/python.exe and absolute paths. The SDK 1.x maintenance line
is explicitly bounded below 2; v2 migration is a future compatibility task.
If `inspect_dxf` returns `drawing_unavailable_or_outside_project`, inspect its
`input_diagnostic` field. It identifies an unset, inaccessible or unavailable
project root, or a missing, inaccessible or invalid drawing path. Its values
do not disclose absolute paths. Restart the client process after changing the
launch arguments to test another session.

## Tools

- review_original_dwg: default autonomous entry for "drawing + question" from the Skill. See [agent intake and parity](agent-original-workflow.md). Same scoped helper as CLI; default summary only.
- inspect_dwg: start with the original DWG, then request hash- and instance-bound candidate fields. See [offline build and protocol](dwg-evidence.md). Requires a trusted .NET 10 reader, no CAD host. No direct quantity or review decisions.
- inspect_dxf: input quality and layer semantics; external reference file paths omitted.
- screen_clear_width: candidate geometry, explicit user-provided threshold.
  Optional paired small_gap_register (relative JSON) and small_gap_pin (independently retained SHA-256); see [small gaps](small-gap.md). Always inspect details.small_gap_review for unresolved or missing evidence, even when another candidate triggers FLAG.
- screen_egress: sampled Euclidean lower bound, provisional table thresholds.
- search_rules: public distilled candidate retrieval only.
- summarize_screenings: planned-obligation coverage, no resolved compliance.
- review_frozen_case: [cross-view identity or plan count](frozen-review.md) for a relative case directory with an independently retained SHA-256 pin. Pass `actions=[]` to request the available actions, then replay the growing prefix. Omit actions for the deterministic policy or use `replay` with an existing relative report path. No freeze, save or approval is exposed. The complete response must fit the subprocess limit.

The MCP service returns only screening data; reviewed numerical decisions still
use the separate operator-controlled CLI and trusted manifest. The local
adapter uses fixed subprocess commands, a dedicated data root, file-size checks,
a 45 s checker timeout and a returned-output limit. It is not a sandbox:
untrusted DWG/DXF should be processed under a restricted OS account or container.
Returned geometry, layer names and rule summaries become visible to the MCP
client and potentially its AI provider. Keep sensitive data out of the configured
root unless disclosure is authorized; no promise of cloud confidentiality.

## Verify

```sh
python -m unittest discover -s tests -p test_mcp_adapter.py -v
```

CI installs the optional SDK and tests a real MCP stdio handshake, tool listing
and tool calls. No claim of compatibility with every specific AI host is made.

Additional tool: screen_design_relations accepts a normalized drawing-package JSON to screen reference integrity and comparable property differences. It does not extract these facts from CAD or attest them.

Windows integration regression: all checker subprocesses receive stdin=DEVNULL, not the MCP transport pipe. CI includes Windows Python 3.12. Startup failure, timeout and malformed JSON have distinct diagnostics. Explicit missing GB identities return NO_EXACT_MATCH, never BM25 substitutes. No change to approval rules.

Seventh read-only tool: inspect_title_blocks. Supported candidate groups include paper/model-space text and nested title-block attributes. Incomplete templates remain UNKNOWN; no authoritative sheet coverage or approval.

inspect_title_blocks optionally accepts a relative calibration JSON path under the same permitted data root. Automatic title review also recognizes closed grid cells in supported frame blocks. See docs/title-cell-calibration.md and docs/engineering-discovery.md.
