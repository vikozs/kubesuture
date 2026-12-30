# KubeSuture

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)

An experimental translator from OpenShift Routes to plain Kubernetes Ingresses.

KubeSuture is one of three tools built from the same one-sentence Kubernetes portability brief,
each written end to end by a different AI assistant: [kubeport](https://github.com/vikozs/kubeport)
(Claude), [kubeproof](https://github.com/vikozs/kubeproof) (GitHub Copilot) and KubeSuture (Gemini).
Gemini read the brief most expansively and pitched a cross-distribution remediation and drift
engine for k3s, managed Kubernetes and OpenShift. The code exactly as Gemini wrote it stays at
[519b597](https://github.com/vikozs/kubesuture/tree/519b597), because the gap between that pitch and
what shipped is part of what the experiment shows. The later commits only make the one command that
exists do its job correctly. The comparison is written up at [kosir.pro/writing/three-ais-three-tools](https://kosir.pro/writing/three-ais-three-tools/).

## What it does today

| Command | Status |
|---|---|
| `kubesuture translate -f route.yaml` | Works. Converts OpenShift `Route` objects into `networking.k8s.io/v1` `Ingress` objects: host, path, service, port and edge TLS. Other kinds are reported as not converted. |
| `kubesuture diagnose` | Not implemented. It says so and exits with 2. |

Not implemented: SCC translation, an edge health daemon, GitOps pull requests.

### Ports

A Route names a port of the pods, an Ingress a port of the Service. Give the Service too, so the
number can be translated:

```bash
kubesuture translate -f route.yaml -f service.yaml > ingress.yaml
```

The Service is only read, it is not part of the output. Without it the number is copied and a
warning is printed; `--service-port 80` sets it by hand.

### What an Ingress cannot say

The YAML goes to stdout, everything you need to know about it to stderr.

- **Refused:** passthrough and reencrypt TLS, Routes limited to certain addresses, Routes without a
  host (unless you give `--host`), and ports that cannot be resolved.
- **Converted with a warning:** split traffic, wildcard hosts, the policy for plain HTTP, and
  OpenShift annotations such as timeouts.
- **Certificates:** a certificate inside the Route becomes a Secret in the output, private key
  included. `externalCertificate` is referenced by name. Otherwise the warning names the Secret to
  create.

Files may hold several documents or a `List`, so `oc get routes,services -o yaml | kubesuture
translate -f -` works.

| Exit code | Meaning |
|---|---|
| 0 | Everything was converted |
| 1 | Something was not converted; the rest is still printed |
| 2 | Bad usage or unreadable input |

## Install

Requires Python 3 and PyYAML.

```bash
pip install pyyaml
curl -fsSL https://raw.githubusercontent.com/vikozs/kubesuture/main/kubesuture.py -o kubesuture
chmod +x kubesuture
./kubesuture translate -f my-route.yaml
```

`install.sh` checks that PyYAML is there, downloads the script and installs it in `/usr/local/bin`
(uses `sudo`). It does not install PyYAML for you.

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT
