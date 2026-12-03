# Running E2E on a local kind control plane (`--local`, up v1 `--provider kind`)

- [Preconditions](#preconditions)
- [Target flags](#target-flags)
- [What the run does](#what-the-run-does)
- [Timings (observed with up v0.55.0)](#timings-observed-with-up-v0550)
- [Reaching the cluster while it runs](#reaching-the-cluster-while-it-runs)
- [Evidence and cleanup](#evidence-and-cleanup)
- [Leaks](#leaks)

Read before running `up test run --e2e --local` (up v1: `--provider kind`). [SKILL.md](../SKILL.md) has what
both targets share. Facts below come from the up v0.55.0 source and runs, and may change between versions;
those tagged up v1.0.0-rc.1 were observed with it.

## Preconditions

- **Docker must be reachable** (`docker info` exits 0). `up` creates the cluster itself through the kind
  library; you need the `kind` CLI only to look inside or clean up.
- **List `kind get clusters` and `docker ps -a` before the run, and keep the lists.** Anything already there
  is not this run's, even with this project's `<project>-uptest-` name (SKILL.md, Never and Phase 2): report it.
- **Don't run `up ctx`, or check a repository, `--public` or the group.** The kind target needs no context or
  profile, and it sideloads the package instead of pushing it
  (`control-plane-project-charter/references/charter/targets.md`), so a failing `up ctx . --short` is not a
  failed precondition here. It does read the default up profile: see targets.md, "Which control plane a run
  uses".
- **On up v1, match the profile's organization.** If the profile `up profile list` marks `*` has an
  ORGANIZATION other than the `<org>` in `spec.repository`, add `--organization <org>` to the target flags:
  without it the XR never composes and the run fails after `timeoutSeconds` (up v1.0.0-rc.1; targets.md,
  "Which control plane a run uses").
- **Credentials are a static Secret** in `extraResources`: `credentials.source: Secret` plus
  `secretRef: {namespace, name, key}`, built from a `UP_*` variable. `source: Upbound` web identity does not work
  on kind. The shapes, the AWS credentials-file format and how to build it in memory are in author-tests'
  `e2e.md` reference.
- **Why the default umask (SKILL.md Phase 2).** `up` writes the local registry's TLS certificate and key
  (`${TMPDIR:-/tmp}/up-local-registry/<cluster>/.certs/`) with your umask, and the registry container runs as a
  non-root user. Under `umask 077` it can't read them and exits; the run waits at `Waiting for package to
  be ready` until `context deadline exceeded`, about 10 min later (observed with up v0.55.0). `docker logs
  <cluster>-registry` shows `open /registry-data/.certs/tls.crt: permission denied`. To protect a credentials
  file, `chmod 600` that file; better, write no file at all. up v1.0.0-rc.1 writes them to
  `${TMPDIR:-/tmp}/crossplane-local-registry/<cluster>/.certs/`, world-readable even under `umask 077`
  (observed with `up project run --provider kind`).
- **A leftover kind cluster can exhaust the host's inotify instances.** On a Linux host with
  `fs.inotify.max_user_instances` at 128, two kind clusters used them up: kube-proxy logged
  `too many open files`, and the run failed at `✗ Creating local development control plane` when the
  Crossplane install timed out (observed once with up v0.55.0). A cluster from another run is not yours to delete
  (above), and the limit is the host's setting: report both.

## Target flags

```bash
up test run "tests/e2etest-<n>" --e2e --local
up test run "tests/e2etest-<n>" --e2e --provider kind     # up v1; --organization <org>: Preconditions
```

inside the run idiom in SKILL.md Phase 4. Optional:

- `--control-plane-version <version>` pins UXP (otherwise `spec.crossplane.version`, otherwise the latest
  stable UXP).
- `--skip-control-plane-cleanup` keeps the cluster after the test. Deleting it, its managed resources first
  (`control-plane-project-charter/references/charter/targets.md`, Teardown and leftovers), and checking the
  cloud are then yours to do or to report.

## What the run does

1. Creates a kind cluster whose name starts `<project>-uptest-` (shortened: below) on the node image
   `xpkg.upbound.io/upbound/kind-node`: Kubernetes v1.37.0 with up v0.55.0 (`kindest/node:v1.37.0` with up
   v1.0.0-rc.1). It also starts a local OCI registry container (`upbound/olareg`).
2. Installs UXP: `spec.crossplane.version` or `--control-plane-version` if set, otherwise **the latest stable
   UXP**. `spec.crossplane.autoUpgrade.channel` is ignored on this path.
3. Sideloads the built package into the local registry.
4. Applies `initResources`, **then** installs the Configuration and waits for its packages, **then** applies
   `extraResources` (Namespace, Secret, ProviderConfig) without waiting for them.
5. Applies the manifests and asserts `defaultConditions` within `timeoutSeconds`.
6. **Tears down after every test that got through steps 1-2, pass or fail:** the test's resources, then the kind
   cluster, the registry and its directory. `spec.skipDelete: true` or `--skip-control-plane-cleanup` skips it,
   and so, silently, does a failure in those steps, or a panic ([Leaks](#leaks)).

The first progress line is `Creating local development control plane...`. up v1.0.0-rc.1 prints no such line:
it creates the cluster while it builds the package, and its first control-plane line is
`Loading packages into control plane...`.

## Timings (observed with up v0.55.0)

| What | Observed |
|---|---|
| Whole run, a small VPC network (cleanup summaries counted 2–7 resources) | ~5–10 min |
| `chainsaw/apply` step | 79–258 s |
| `timeoutSeconds` that test set | 1200 (the Go scaffold writes 300) |

Size `timeoutSeconds` to what you provision (author-tests' `e2e.md` reference); an EKS cluster needs far more.

## Reaching the cluster while it runs

The cluster exists only during the run. Its name is `<project>-uptest-<test>` shortened: observed with up
v0.55.0, a 56-character name became its first 49 characters, ending in `-`; with up v1.0.0-rc.1, a 54-character
one became its first 49. Don't derive it, and don't wait on
a word such as `cluster`: find it with `kind get clusters`, the entry starting `<project>-uptest-` that was not
in your list from before the run. The registry container is `<cluster>-registry` with both.

```bash
kind get clusters                                   # the new entry starting <project>-uptest-
KCFG=$(mktemp -t kubeconfig-e2e.XXXXXX); ok=
for _ in $(seq 1 10); do                            # the file can be empty early on: retry, at most ~100 s
  kind get kubeconfig --name <cluster> > "$KCFG" && kubectl --kubeconfig "$KCFG" --request-timeout=5s get ns &&
    { ok=1; break; }
  sleep 5
done
if [ -n "$ok" ]; then
  echo "kubeconfig: $KCFG"                          # reuse the path: the variable is gone by your next command
else
  echo "no working kubeconfig for <cluster> after 10 tries (left in $KCFG)"
fi
```

`get managed` needs a provider installed: wait for `✓ Waiting for package to be ready`.

Once the run has exited **and the [Leaks](#leaks) check is clean**, `rm -f <kubeconfig>`: the cluster it
points at is gone, and the file is this run's leftover (charter §9). Until then keep it: a run that leaked (a
failure creating it, a panic, a killed run, `--skip-control-plane-cleanup`) left the cluster running, and
cleaning it up needs this kubeconfig.

Use `kind get kubeconfig`, not a kubeconfig `up` leaves in `/tmp`: observed with up v0.55.0,
`/tmp/up-*.kubeconfig` was empty (0 bytes), and the test's own `/tmp/<test><random>/kubeconfig.yaml` was gone by
the next read.

If the run never got past the package install, check that before tracing any managed resource:
`docker logs <cluster>-registry` (the umask precondition), then `kubectl get pkgrev -o wide` and `kubectl
describe configuration`. Then use the brief in [troubleshooting.md](troubleshooting.md).

### Reading a status during the run (an `E2ETest` can't assert one)

An `E2ETest` can't assert a status field or condition (author-tests' `e2e.md` reference). To read one, take
it inside the one run you need anyway, and **watch rather than poll**: the delete starts about a second after
the assert sees `Ready` (observed with up v0.55.0), so a read every few seconds misses the one moment the
status is complete. Wait, bounded, until the XR exists, then watch that one object (`get managed -w` fails:
`managed` is a category), bounded too. Run the wait and the watch as two separate commands: each is sized to a
whole command's timeout, so together they would overrun it.

```bash
for _ in $(seq 1 <tries>); do                       # until the XR exists, or the run ends: <tries> x ~10 s
  grep -q '^EXIT=' /tmp/e2e-<n>.log && break
  kind get kubeconfig --name <cluster> > <kubeconfig> 2>/dev/null &&
    kubectl --kubeconfig <kubeconfig> --request-timeout=5s get <xr-kind> <xr-name> -n <namespace> >/dev/null 2>&1 &&
    break
  sleep 5
done
```

```bash
kubectl --kubeconfig <kubeconfig> --request-timeout=<seconds>s get <xr-kind> <xr-name> -n <namespace> -w \
  -o jsonpath='{.status.conditions[?(@.type=="Ready")].status} {.status}{"\n"}' >> /tmp/e2e-<n>-status.txt 2>&1
grep '^True ' /tmp/e2e-<n>-status.txt | tail -1      # the last read taken while Ready
```

Size `<tries>` (about 10 s each) and `<seconds>` each to fit one command's timeout: 10 tries and 100 s for a
2-minute limit. If the wait ends without the XR and before `EXIT=` is in the log, run it again. The watch prints
one line per change and ends with the cluster or after `<seconds>`: on a watch, kubectl applies
`--request-timeout` to the whole response, so it is the time limit (stock macOS has no `timeout`). If it ends
before `EXIT=` is in the log, start it again (it prints the current state first). Give every other `kubectl` call
`--request-timeout`: one without it hung for 150 s once the cluster was gone. A composed resource is read the same
way, one watch per object.

Quote it as **"read-back, not asserted"**, with its `Ready` condition: a read while `Ready` is `False` can be
partial. It is not a provider read. A missed window: [SKILL.md](../SKILL.md), Never. It is report
evidence, never a pass condition (author-tests' `e2e.md` reference).

The resource tables the log prints during the assert are progress output, not a read-back: in the runs observed
with up v0.55.0, none showed the XR `Ready` although the assert passed. Quote the assert's `PASS` line, never a
table as a resource's state.

### A provider read

A provider read races the teardown: the last id can land about a second before the XR's `Ready`, the delete
within 1–2 s after (observed with up v0.55.0). Never wait for all ids or for `Ready`: per managed resource kind,
run the loop above with `get <kind>.<group> -n <namespace>` as the run starts, then this watch, reading each
resource when its own external name appears:

```bash
kubectl --kubeconfig <kubeconfig> --request-timeout=<seconds>s get <kind>.<group> -n <namespace> -w \
  -o jsonpath='{.metadata.name} {.metadata.annotations.crossplane\.io/external-name}{"\n"}' |
while read -r name id; do              # reads run in parallel; failed reads retry on the next change
  [ -n "$id" ] && ! grep -qs "^$name " /tmp/e2e-<n>-provider.txt &&
    out=$(<provider read of "$id">) && echo "$name $id $out" >> /tmp/e2e-<n>-provider.txt &
done
```

## Evidence and cleanup

After the run the cluster is gone, so `kubectl get managed` no longer works. The evidence is:

- **The log's `Cleanup summary: N deleted, 0 remaining` line**, quoted. A remaining count above 0 means the
  cluster was deleted with managed resources on it: their cloud resources are orphaned (what to report:
  `control-plane-project-charter/references/charter/targets.md`, Teardown and leftovers). `N` counts only
  what outlived the test's own delete step: `0 remaining` doesn't prove the cloud is clean.
- **A provider read taken during the run**, quoted.
- **Leftovers, checked in the provider's API** by the names or tags the test used, not in Kubernetes. Don't
  assume a provider CLI exists: `command -v <cli>` first, then use whatever is installed (observed: no `aws`
  CLI, but an SDK such as boto3). If neither is available, say the leftovers were not checked. A name or tag
  match is a candidate, not proof it is this run's (`control-plane-project-charter/references/charter/targets.md`).
- **`kind get clusters`** lists no `<project>-uptest-*` cluster beyond those in your list from before the run.

## Leaks

- **A failure while creating the control plane leaks the cluster, silently.** Once kind has created
  the cluster, a failure before `up` has its control plane back skips teardown with no message: the UXP
  install (a bad `--control-plane-version` or Helm value), the license, the pull secret, the registry, the
  image config, `setupTimeoutSeconds` running out, or an interrupt, all during `Creating local development
  control plane`. The kind cluster, `<cluster>-registry` and `${TMPDIR:-/tmp}/up-local-registry/<cluster>/` (up v1:
  `crossplane-local-registry/`) stay
  behind (observed with up v0.55.0: `✗ Creating local development control plane`, and no `Tearing down`
  line). kind cleans up after a failure inside its own create. A later setup failure (sideload,
  `initResources`, the package wait, `extraResources`) is torn down. An `E2ETest` without `timeoutSeconds` panics after setup (exit 2) and leaks
  the same way, as does a run killed by a command timeout. After any run whose log has no
  `Tearing down test control plane` line, run `kind get clusters` and `docker ps -a`.
- **Remove only what this run created:** the cluster `kind get clusters` lists for this run, with
  `kind delete cluster --name <cluster>`, and only once no managed resource is left on it: delete its XRs and
  wait first (`control-plane-project-charter/references/charter/targets.md`, Teardown and leftovers). Anything
  else on the machine is the user's.
- **`kind delete cluster` leaves the registry container behind**
  (`control-plane-project-charter/references/charter/targets.md`). If you delete a leaked cluster by hand, check
  `docker ps -a` for this run's registry container (`upbound/olareg`) and remove it with
  `docker rm -f -v <container>`, then `rm -rf ${TMPDIR:-/tmp}/up-local-registry/<cluster>` (up v1:
  `crossplane-local-registry/<cluster>`).
