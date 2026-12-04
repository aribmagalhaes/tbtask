# OFPR-1 Reviewer Release

The canonical prompt is `OFPR-1_Final_Prompt.md`. Its bytes are identical to `task/instruction.md` and to `instruction.md` in the audited public ZIP. The public files preserve the original Batch 4 payload apart from the application staging rule added to `app/docs/grading.md`. The complete task tree and the receipts in this checkpoint are private reviewer materials.

## Assemble the reviewer release

Keep the four solution ZIPs together. From the directory containing those ZIPs,
run the following commands to assemble and verify them on Linux. The public ZIP
and standalone prompt are separate distribution files. The assembled `task/`
contains everything Harbor needs to build the agent and verifier environments.

```sh
release_dir=$(mktemp -d)
for part in 1 2 3 4; do
  unzip -n "OFPR-1_Solution_Part_${part}_of_4.zip" -d "$release_dir"
done
cd "$release_dir"
sha256sum -c MANIFEST.sha256
(cd task/tests/private && sha256sum -c MANIFEST.sha256)
(cd task/tests/private/b06 && sha256sum -c MANIFEST.sha256)
test -x task/solution/solve.sh
test -x task/tests/test.sh
test -x task/environment/app/offerplan/bin/offerplan
```

Part 1 holds the assembly directions, file hashes, task configuration and
instruction. Part 2 holds the agent environment. Part 3 holds the reference and
verifier environments. Part 4 holds the private qualification records.
The ZIPs retain executable permissions when extracted with `unzip` on Linux.

The public ZIP contains 538 files and is 9,230,992 bytes. Its SHA-256 is
`98af77e88a7c0280ccf8b88d1e96a546ef87d30bf5730ba57760648002ce690a`.
The standalone prompt SHA-256 is
`525b2ef59a6d1feeb6de878a68a72691e38c7e3b6fe2a122f6c7d77aebedce88`.
Use the Harbor commands below from the assembled release directory.

## Harbor tree

The task targets schema 1.3 with separate agent and verifier environments. The verifier receives the `/app/offerplan` application directory. It reads authoritative docs from its own image, regenerates the corrected Batch 7 roster, makes the official invocation in an isolated process namespace, and publishes the numeric reward under `/logs/verifier`. All dependencies are installed at container build time. The verifier Docker Compose override applies only to the verifier and permits the nested namespaces used by Bubblewrap. The inner candidate namespace has its capabilities dropped and network socket creation denied. See the upstream instructions applicable to the layout. [Separate verifier conversion guide](https://github.com/harbor-framework/terminal-bench/blob/main/docs/SEPARATE_VERIFIER_CONVERSION.md) · [Harbor environment documentation](https://github.com/harbor-framework/harbor/blob/main/docs-mintlify/tasks/environment.mdx)

The official Docker runs require Harbor with separate-verifier support and a Linux Docker host that permits nested user and PID namespaces. From the extracted checkpoint, the official commands are:

```sh
harbor run -p ./task -a oracle -e docker
harbor run -p ./task -a nop -e docker
```

The declared artifact and agent names follow the official configuration and CLI. [Harbor task configuration](https://github.com/harbor-framework/harbor/blob/main/docs-mintlify/tasks/configuration.mdx) · [Harbor run command](https://github.com/harbor-framework/docs/blob/main/cli/run.mdx)

## Local qualification

The local qualification uses the same staged solution installer and the protected verifier from clean archive extractions. It uses Bubblewrap and the packaged namespace rules, with the native host's Python and NumPy. Docker and the Harbor executable were unavailable on this host, so the receipts establish native local behavior. The separate verifier container and artifact transfer still require an official Harbor run. A root-mapped namespace probe independently checked the verifier's root execution branch and ordinary rejection cases.

The complete reference runs generate every retailer and run the lifecycle suite. The no-op runs hand over the unchanged public application and use the full corrected hidden roster. A separate direct score records legal yet materially underperforming no-op results on a compact pack. The reduced schedule uses two CPUs with the same roster, input manifest, constraints and scoring constants as the four-CPU schedule.

Phase timings separate generation, input validation, candidate staging, namespace startup, candidate execution, scoring, lifecycle validation, and cleanup. Namespace startup is measured through Bubblewrap's ready notification with approximately 20 ms sampling precision. Process-tree RSS is sampled on the local host. The lifecycle phase includes negative invocations and their fixtures. Output hashes cover all 72 managed reference files.

A local run can be reproduced from an extracted archive without creating `/app` on the host:

```sh
sha256sum -c MANIFEST.sha256
(cd task/tests/private && sha256sum -c MANIFEST.sha256)
mkdir -p /absolute/replay-app /absolute/replay-logs
cp -r task/environment/app/docs /absolute/replay-app/
task/solution/solve.sh /absolute/replay-app
taskset -c 0-3 task/tests/test.sh /absolute/replay-app /absolute/replay-logs
```

Choose CPU IDs that exist in the host's allowed affinity mask. The release receipts record the checked gate outcomes and the exact prompt, input, and output hashes.
